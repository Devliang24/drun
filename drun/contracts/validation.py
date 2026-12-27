"""Contract checks consume rendered transport values, without mutating them."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from itertools import islice
from urllib.parse import parse_qs, urlsplit

from drun.api.binding import dynamic
from drun.utils.errors import LoadError


def pointer(parts):
    return "".join("/" + str(s).replace("~", "~0").replace("/", "~1") for s in parts)


def normalize(schema, dialect, side):
    if isinstance(schema, bool):
        return schema
    if not isinstance(schema, dict):
        raise ValueError("schema")
    if any(
        k in schema
        for k in (
            "$id",
            "$dynamicRef",
            "$recursiveRef",
            "$anchor",
            "$vocabulary",
            "discriminator",
            "$dynamicAnchor",
        )
    ):
        raise ValueError("unsupported dialect feature")
    if "$ref" in schema and not re.fullmatch(r"#/\$defs/ref\d+", str(schema["$ref"])):
        raise ValueError("unbundled reference")
    out = dict(schema)
    if "$schema" in out and out.pop("$schema") not in (
        "https://json-schema.org/draft/2020-12/schema",
        "https://spec.openapis.org/oas/3.1/dialect/base",
    ):
        raise ValueError("unsupported dialect")
    convert = lambda sub: normalize(sub, dialect, side)
    for k in ("properties", "$defs", "patternProperties", "dependentSchemas"):
        if k in out:
            out[k] = {n: convert(o) for n, o in out[k].items()}
    for k in (
        "items",
        "additionalProperties",
        "not",
        "contains",
        "if",
        "then",
        "else",
        "propertyNames",
        "unevaluatedProperties",
        "unevaluatedItems",
    ):
        if k in out:
            out[k] = convert(out[k])
    for k in ("oneOf", "anyOf", "allOf", "prefixItems"):
        if k in out:
            out[k] = list(map(convert, out[k]))
    if "required" in out and isinstance(out["required"], list):
        omit = "readOnly" if side == "request" else "writeOnly"
        out["required"] = [
            k
            for k in out["required"]
            if not (
                isinstance(out.get("properties", {}).get(k), dict) and out["properties"][k].get(omit)
            )
        ]
    if dialect == "3.0":
        if out.pop("nullable", False) and "type" in out:
            out["type"] = [out["type"], "null"]
        for k in ("minimum", "maximum"):
            key = "exclusive" + k.capitalize()
            if isinstance(out.get(key), bool) and out.pop(key):
                out[key] = out.pop(k)
    return out


@lru_cache(maxsize=256)
def compile_schema(raw, dialect, side):
    from jsonschema import Draft202012Validator
    from referencing import Registry

    schema, refs = json.loads(raw)
    data = {"$defs": refs, "allOf": [schema]}
    data = normalize(data, dialect, side)
    Draft202012Validator.check_schema(data)
    return Draft202012Validator(data, registry=Registry())


def validator(op, schema, side):
    return compile_schema(json.dumps([schema, op.refs], sort_keys=True), op.dialect, side)


def wire_value(v, schema):
    if not isinstance(schema, dict):
        return v
    typ = schema.get("type")
    if typ == "array":
        return [wire_value(x, schema.get("items")) for x in (v if isinstance(v, list) else [v])]
    if isinstance(v, str) and typ in ("number", "integer", "boolean"):
        try:
            return json.loads(v)
        except ValueError:
            return v
    if typ == "string" and isinstance(v, (int, float)):
        return str(v)
    return v


def media(content, mime):
    mime = (mime or "").split(";")[0].strip().lower()
    choices = {k.lower(): v for k, v in content.items()}
    for m in (mime, mime.split("/")[0] + "/*", "*/*"):
        if m in choices:
            return m, choices[m]
    return None, {}


def blocked(result):
    return result.get("mode") == "strict" and result.get("status") in (
        "failed",
        "error",
        "unsupported",
    )


def preflight(binding):
    policy = binding.policy
    if not isinstance(policy.get("expect_violations", []), list):
        raise LoadError("Invalid expect_violations")
    if policy.get("expect_violations") and policy["request"] != "strict":
        raise LoadError("Expected violations require strict request validation")
    for v in policy.get("expect_violations", []):
        if (
            not isinstance(v, dict)
            or set(v) != {"path", "keyword", "location"}
            or not all(isinstance(k, str) for k in v.values())
            or v["keyword"] in ("unsupported", "error")
        ):
            raise LoadError("Invalid expect_violations")
    op = binding.op
    for side in ("request", "response"):
        if policy[side] != "strict":
            continue
        d = op.definition
        nodes = (
            [p for group in d["parameters"].values() for p in group.values()]
            if side == "request"
            else []
        )
        for obj in [d["requestBody"]] if side == "request" else d["responses"].values():
            nodes.extend(obj.get("content", {}).values())
            nodes.extend(obj.get("headers", {}).values())
        if side == "response":
            nodes.extend(policy.get("stream", {}).get("events", {}).values())
        try:
            if side == "response" and not op.definition["responses"]:
                raise ValueError("No response branch")
            validator(op, {}, side)
            for node in nodes:
                if "schema" in node:
                    validator(op, node["schema"], side)
        except ImportError as exc:
            raise LoadError("Install drun[contracts] for strict validation") from exc
        except Exception as exc:
            raise LoadError(f"DRUN-CONTRACT-006 Invalid or unsupported schema for {op.id}") from exc


class Inspection:
    def __init__(self, binding, side, preview=False):
        self.binding = binding
        self.op = binding.op
        self.side = side
        self.preview = preview
        self.result = dict(mode=binding.policy[side], status="passed", violations=[], checked=[])
        self.deferred = False

    def issue(self, loc, path, keyword, **extra):
        issues = self.result["violations"]
        if len(issues) >= 50:
            self.result["truncated"] = True
            return
        issues.append(
            dict(
                code="DRUN-CONTRACT-" + keyword.upper(),
                location=loc,
                path=path,
                keyword=keyword,
                **extra,
            )
        )

    def check(self, loc, path, value, schema):
        if self.preview and dynamic(value):
            self.deferred = True
            return
        try:
            engine = validator(self.op, schema, self.side)
            if loc not in ("body", "event"):
                value = wire_value(value, schema)
            if loc != "event" or len(self.result["checked"]) < 50:
                self.result["checked"].append(loc + path)
            for err in islice(engine.iter_errors(value), 51):
                suffix = pointer(err.absolute_path)
                if err.validator == "required" and isinstance(err.instance, dict):
                    for key in err.validator_value:
                        if key not in err.instance and not any(
                            x["path"] == path + suffix + pointer([key]) and x["location"] == loc
                            for x in self.result["violations"]
                        ):
                            self.issue(
                                loc,
                                path + suffix + pointer([key]),
                                "required",
                                schema_path=pointer(err.absolute_schema_path),
                            )
                else:
                    self.issue(
                        loc,
                        path + suffix,
                        str(err.validator or "invalid"),
                        schema_path=pointer(err.absolute_schema_path),
                        actual_type=type(err.instance).__name__,
                    )
        except (ImportError, ValueError, RecursionError):
            self.issue(loc, path, "unsupported")
        except Exception:
            self.issue(loc, path, "error")

    def parameters(self, groups, values):
        for loc, params in groups.items():
            for key, p in params.items():
                name = key.lower() if loc == "header" else key
                if name not in values.get(loc, {}):
                    if loc == "path" or p.get("required"):
                        if self.preview and loc in ("header", "cookie"):
                            self.deferred = True
                        else:
                            self.issue(loc, pointer([key]), "required")
                    continue
                if (
                    p.get("style") not in (None, "form", "simple")
                    or (
                        p.get("explode") is False
                        and loc == "query"
                        and isinstance(values[loc][name], list)
                    )
                    or ("schema" not in p and "content" in p)
                ):
                    self.issue(loc, pointer([key]), "unsupported")
                else:
                    self.check(loc, pointer([key]), values[loc][name], p.get("schema", {}))

    def request(self, data, headers):
        params = {
            k: v[0] if len(v) == 1 else v
            for k, v in parse_qs(urlsplit(data["path"]).query, keep_blank_values=True).items()
        }
        params.update(data.get("params") or {})
        cookies = {
            s.split("=", 1)[0].strip(): s.split("=", 1)[1]
            for s in headers.get("cookie", "").split(";")
            if "=" in s
        }
        path = self.binding.match(data["path"])
        if data.get("files") is not None:
            headers.setdefault("content-type", "multipart/form-data")
        elif data.get("body") is not None:
            headers.setdefault("content-type", "application/json")
        elif data.get("data") is not None:
            headers.setdefault("content-type", "application/x-www-form-urlencoded")
        if data.get("auth"):
            headers.setdefault("authorization", "present")
        self.parameters(
            self.op.definition["parameters"],
            dict(
                path=path,
                header=headers,
                query=params,
                cookie=cookies,
                formData={**(data.get("data") or {}), **(data.get("files") or {})}
                if isinstance(data.get("data", {}), dict)
                else {},
            ),
        )
        spec = self.op.definition["requestBody"]
        if not spec:
            return
        if data.get("files") is not None:
            mime = "multipart/form-data"
            value = {**(data.get("data") or {}), **{k: "binary" for k in data["files"]}}
        elif data.get("data") is not None:
            mime = "application/x-www-form-urlencoded"
            value = data["data"]
        elif data.get("body") is not None:
            mime = "application/json"
            value = data["body"]
        else:
            if spec.get("required"):
                self.issue("body", "", "required")
            return
        m, node = media(spec.get("content", {}), headers.get("content-type", mime))
        if not m:
            self.issue("body", "", "media_type")
        elif "schema" in node:
            if mime != "application/json" and isinstance(value, dict):
                props = node["schema"].get("properties", {})
                value = {k: wire_value(v, props.get(k)) for k, v in value.items()}
            self.check("body", "", value, node["schema"])

    def response(self, data, headers):
        code = str(data.get("status_code"))
        choices = self.op.definition["responses"]
        key = next((s for s in (code, code[:1] + "XX", "default") if s in choices), None)
        self.result["matched_status"] = key
        if key is None:
            self.issue("response", "", "status")
            return
        spec = choices[key]
        self.parameters({"header": spec.get("headers", {})}, {"header": headers})
        raw = data.get("raw_bytes")
        body = data.get("body")
        if self.op.method == "HEAD" or code in ("204", "304"):
            if raw:
                self.issue("body", "", "unexpected")
            return
        content = spec.get("content")
        if not content and not self.binding.policy.get("stream"):
            return
        if not content:
            content = {"text/event-stream": {}}
        mime = (data.get("content_type") or headers.get("content-type", "")).split(";")[0].lower()
        m, node = media(content, mime)
        self.result["media_type"] = m
        if not m:
            self.issue("body", "", "media_type")
        elif "stream_summary" in data:
            if data["stream_summary"].get("error"):
                self.issue("event", "", "interrupted")
            rules = self.binding.policy.get("stream", {}).get("events", {})
            seen = set()
            for index, event in enumerate(data.get("stream_events", [])):
                kind = event.get("event")
                if kind in rules:
                    seen.add(kind)
                    self.check(
                        "event",
                        pointer([index]),
                        event.get("data"),
                        rules[kind]["schema"],
                    )
            for kind, rule in rules.items():
                if kind not in seen and rule.get("required"):
                    self.issue("event", pointer([kind]), "required")
        elif "schema" in node:
            if mime == "application/json" or mime.endswith("+json"):
                if raw is not None:
                    try:
                        body = json.loads(raw)
                    except ValueError:
                        self.issue("body", "", "invalid_json")
                        return
            elif not mime.startswith("text/"):
                self.issue("body", "", "unsupported")
                return
            self.check("body", "", body, node["schema"])

    def run(self, data, defaults=None):
        r = self.result
        if r["mode"] == "off":
            r["status"] = "skipped"
            return r
        try:
            headers = {
                k.lower(): v
                for group in (defaults or {}, data.get("headers") or {})
                for k, v in group.items()
            }
            if self.side == "request":
                self.request(data, headers)
            else:
                self.response(data, headers)
        except Exception:
            self.issue(self.side, "", "error")
        expected = self.binding.policy.get("expect_violations", []) if self.side == "request" else []
        for want in expected:
            hit = next(
                (
                    v
                    for v in r["violations"]
                    if all(v.get(k) == x for k, x in want.items()) and not v.get("expected")
                ),
                None,
            )
            if hit:
                hit["expected"] = True
            elif not self.deferred:
                self.issue(want["location"], want["path"], "expected_missing")
        errors = {v["keyword"] for v in r["violations"] if not v.get("expected")}
        if "error" in errors:
            r["status"] = "error"
        elif "unsupported" in errors:
            r["status"] = "unsupported"
        elif errors or r.get("truncated"):
            r["status"] = "failed" if r["mode"] == "strict" else "warning"
        elif self.deferred:
            r["status"] = "deferred"
        return r


def inspect_request(step, request, headers=None, preview=False):
    return Inspection(step.binding, "request", preview).run(request, headers)


def inspect_response(step, response):
    return Inspection(step.binding, "response").run(response)

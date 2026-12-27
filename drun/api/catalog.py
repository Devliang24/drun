"""Offline, project-scoped API assets. One bundle per operation, including reachable schemas."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import yaml

from drun.utils.errors import LoadError

CATALOG = "apis/catalog.yaml"
METHODS = {"get", "put", "post", "delete", "patch", "options", "head", "trace"}
NAME = re.compile(r"[A-Za-z0-9_][\w.-]*$")
LIMIT = 16 * 1024 * 1024


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def root_for(file: Path):
    here = file.resolve()
    if here.is_file():
        here = here.parent
    for parent in (here, *here.parents):
        if (parent / CATALOG).is_file():
            return parent
        if (parent / ".git").exists():
            break
    from drun.loader.collector import find_project_root

    return find_project_root(file) or here


def local(root, path):
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise LoadError("Asset escapes project root")
    return resolved


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        out = {}
        for key, value in node.value:
            k = (
                key.value
                if isinstance(key, yaml.ScalarNode)
                else str(self.construct_object(key, deep=True))
            )
            if k in out:
                raise LoadError(f"Duplicate key at line {key.start_mark.line + 1}")
            out[k] = self.construct_object(value, deep=deep)
        return out


def parse(raw, source):
    try:
        if len(raw) > LIMIT:
            raise LoadError("Asset exceeds 16 MiB")

        def pairs(items):
            out = dict(items)
            if len(out) != len(items):
                raise LoadError("Duplicate JSON key")
            return out

        data = (
            json.loads(raw, object_pairs_hook=pairs)
            if str(source).endswith(".json")
            else yaml.load(raw, Loader=Loader)
        )
        if not isinstance(data, dict):
            raise LoadError("Expected an object")
        seen = set()

        def check(obj, level):
            if level > 100:
                raise LoadError("Asset nesting limit exceeded")
            if isinstance(obj, (list, dict)):
                if id(obj) in seen:
                    raise LoadError("Use $ref instead of YAML aliases")
                seen.add(id(obj))
                for v in obj.values() if isinstance(obj, dict) else obj:
                    check(v, level + 1)

        check(data, 0)
        return data
    except (yaml.YAMLError, ValueError, RecursionError, TypeError) as e:
        raise LoadError(f"Invalid document {source}") from e


@dataclass
class Operation:
    id: str
    method: str
    path: str
    source: str
    dialect: str
    definition: dict
    refs: dict = field(default_factory=dict)
    files: set = field(default_factory=set)

    @property
    def fingerprint(self):
        return digest([self.method, self.path, self.dialect, self.definition, self.refs])

    def summary(self):
        return dict(
            id=self.id,
            method=self.method,
            path=self.path,
            source=self.source,
            dialect=self.dialect,
            deprecated=self.definition.get("deprecated", False),
            fingerprint=self.fingerprint,
        )


class Bundle:
    def __init__(self, read, source):
        self.read = read
        self.files = {source}
        self.refs = {}
        self.targets = {}

    def target(self, ref, source):
        if not isinstance(ref, str) or ":" in ref.split("#")[0] or ref.startswith(("/", "\\")):
            raise LoadError("Only local references are supported")
        name, _, fragment = ref.partition("#")
        file = self.read.canonical(Path(source).parent / unquote(name)) if name else source
        self.files.add(file)
        obj = self.read(file)
        if fragment and not fragment.startswith("/"):
            raise LoadError("Expected JSON Pointer")
        try:
            for key in unquote(fragment).split("/")[1:]:
                key = key.replace("~1", "/").replace("~0", "~")
                obj = obj[int(key)] if isinstance(obj, list) else obj[key]
        except (ValueError, KeyError, TypeError, IndexError) as e:
            raise LoadError(f"Missing reference in {file}: #{fragment}") from e
        return file, fragment, obj

    def expand(self, obj, source, depth=0, schema=False):
        if depth > 100:
            raise LoadError("Reference depth limit exceeded")
        if isinstance(obj, list):
            return [self.expand(i, source, depth + 1, schema) for i in obj]
        if not isinstance(obj, dict):
            return obj
        out = {}
        if isinstance(obj.get("$ref"), str):
            file, fragment, target = self.target(obj["$ref"], source)
            if schema:
                key = (file, fragment)
                if key not in self.targets:
                    name = f"ref{len(self.targets)}"
                    self.targets[key] = name
                    self.refs[name] = self.expand(target, file, depth + 1, True)
                out["$ref"] = "#/$defs/" + self.targets[key]
            else:
                out.update(self.expand(target, file, depth + 1))
        for k, v in obj.items():
            if k == "$ref" and isinstance(v, str):
                continue
            if k in ("example", "examples", "default", "enum", "const") and (schema or k != "default"):
                out[k] = v
            elif (
                schema
                and k
                in (
                    "properties",
                    "patternProperties",
                    "$defs",
                    "definitions",
                    "dependentSchemas",
                )
                and isinstance(v, dict)
            ):
                out[k] = {n: self.expand(w, source, depth + 1, True) for n, w in v.items()}
            else:
                out[k] = self.expand(v, source, depth + 1, schema or k == "schema")
        return out


class Documents:
    def __init__(self, root, reader=None):
        self.root = root.resolve()
        self.reader = reader
        self.docs = {}
        self.hashes = {}

    def canonical(self, path):
        return local(self.root, path).relative_to(self.root).as_posix()

    def __call__(self, path):
        name = self.canonical(path)
        if name not in self.docs:
            if len(self.docs) >= 512:
                raise LoadError("Too many asset files")
            try:
                raw = self.reader(name) if self.reader else (self.root / name).read_bytes()
                self.docs[name] = parse(raw, name)
                self.hashes[name] = hashlib.sha256(raw).hexdigest()
            except OSError as e:
                raise LoadError(f"Missing or unreadable asset {name}") from e
        return self.docs[name]


def normalize(op, doc, common, swagger):
    params = {}
    for group in (common, op.get("parameters", [])):
        pairs = [(p["in"], p["name"].lower() if p["in"] == "header" else p["name"]) for p in group]
        if len(pairs) != len(set(pairs)):
            raise LoadError("Duplicate operation parameter")
    body = op.get("requestBody", {})
    for p in [*common, *op.get("parameters", [])]:
        loc, name = p["in"], p["name"]
        if loc == "body":
            body = {
                "required": p.get("required", False),
                "content": {
                    m: {"schema": p["schema"]}
                    for m in op.get("consumes", doc.get("consumes", ["application/json"]))
                },
            }
            continue
        if loc not in ("path", "query", "header", "cookie", "formData"):
            raise LoadError("Unsupported parameter location")
        if swagger and "schema" not in p:
            p = {
                **p,
                "schema": {
                    k: v for k, v in p.items() if k not in ("in", "name", "required", "collectionFormat")
                },
            }
        params.setdefault(loc, {})[name] = p
    responses = {}
    for status, res in op.get("responses", {}).items():
        if not re.fullmatch(r"(default|[1-5](?:[0-9]{2}|XX))", str(status)):
            raise LoadError(f"Invalid response status {status}")
        if "schema" in res:
            res = {
                **res,
                "content": {
                    m: {"schema": res["schema"]}
                    for m in op.get("produces", doc.get("produces", ["application/json"]))
                },
            }
        responses[str(status)] = res
    if any(k in op for k in ("default_headers",)):
        from drun.utils.mask import mask_headers

        headers = op["default_headers"]
        if not isinstance(headers, dict) or any(
            not isinstance(v, str)
            or "$" in v
            or "{{" in v
            or mask_headers({k: "x"})[k] != "x"
            or k.lower() in ("host", "content-length", "transfer-encoding")
            for k, v in headers.items()
        ):
            raise LoadError("Use public literal defaults only")
    return dict(
        default_headers=op.get("default_headers", {}),
        parameters=params,
        requestBody=body,
        responses=responses,
        deprecated=op.get("deprecated", False),
        security=op.get("security", doc.get("security", [])),
    )


class Catalog:
    def __init__(self, root, config=None, reader=None):
        self.root = Path(root).resolve()
        self.read = Documents(self.root, reader)
        self.config = self.read(CATALOG) if config is None else config
        if not isinstance(self.config.get("defaults", {}), dict):
            raise LoadError("Invalid catalog defaults")
        self.operations = {}
        self.defaults = self.config.get("defaults", {}).get("contract", {})
        self.aliases = self.config.get("aliases", {})
        try:
            if not isinstance(self.defaults, dict) or not isinstance(self.aliases, dict):
                raise LoadError("Expected mappings for defaults.contract and aliases")
            if self.config.get("version") != 1:
                raise LoadError("Expected catalog version 1")
            seen = set()
            for item in self.config["sources"]:
                ns = item["namespace"]
                if ns in seen or not NAME.fullmatch(ns):
                    raise LoadError(f"Duplicate or invalid namespace {ns}")
                seen.add(ns)
                self.add(ns, self.read.canonical(item["path"]), item.get("type", "openapi"))
            for file in self.config.get("overrides", []):
                file = self.read.canonical(file)
                for name, changes in self.read(file)["apis"].items():
                    api = self.get(name)
                    if set(changes) - set(api.definition) or "default_headers" in changes:
                        raise LoadError(f"Unknown override for {name}")
                    bundle = Bundle(self.read, file)
                    bundle.targets = {("existing", k): k for k in api.refs}

                    def overlay(existing, patch):
                        result = dict(existing)
                        for k, v in patch.items():
                            result[k] = (
                                overlay(result[k], v)
                                if isinstance(v, dict) and isinstance(result.get(k), dict)
                                else v
                            )
                        return result

                    api.definition = overlay(api.definition, bundle.expand(changes, file))
                    api.files.update(bundle.files)
                    api.refs.update(bundle.refs)
                    self.check_paths(api)
            for name, target in self.aliases.items():
                if name in self.operations or target not in self.operations:
                    raise LoadError(f"Invalid alias {name}")
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as e:
            raise LoadError(f"Invalid catalog or operation ({type(e).__name__})") from e

    def get(self, name):
        key = self.aliases.get(name, name)
        if key not in self.operations:
            raise LoadError(f"DRUN-API-001 Unknown API {name}")
        return self.operations[key]

    def check_paths(self, api):
        if (
            not api.path.startswith("/")
            or api.path.startswith("//")
            or any(x in api.path for x in ("\\", "$", "?", "#", "{{", ".."))
        ):
            raise LoadError(f"Invalid relative path for {api.id}")
        if set(re.findall(r"{([^{}]+)}", api.path)) != set(api.definition["parameters"].get("path", {})):
            raise LoadError(f"DRUN-API-003 Path parameter mismatch for {api.id}")

    def add(self, ns, file, kind):
        doc = self.read(file)
        swagger = doc.get("swagger") == "2.0"
        manual = kind == "drun"
        dialect = "3.1" if manual else "3.0" if swagger else str(doc.get("openapi", ""))[:3]
        if kind not in ("openapi", "drun") or dialect not in ("3.0", "3.1"):
            raise LoadError(f"Unknown format {file}")

        def entries():
            if manual:
                for key, op in doc["apis"].items():
                    yield key, op["method"].lower(), op["path"], op, [], file
            else:
                for path, item in doc["paths"].items():
                    source = file
                    if "$ref" in item:
                        source, _, item = Bundle(self.read, file).target(item["$ref"], file)
                        if "$ref" in item:
                            raise LoadError("Nested path-item references unsupported")
                    for method, op in item.items():
                        if method.lower() not in METHODS:
                            continue
                        stable = (
                            method.upper()
                            + "_"
                            + re.sub(r"\W+", "_", path.strip("/").replace("{", "by_")).strip("_")
                        )
                        yield (
                            op.get("operationId") or stable,
                            method.lower(),
                            path,
                            op,
                            item.get("parameters", []),
                            source,
                        )

        for key, method, path, op, common, source in entries():
            name = ns + "." + key
            if not NAME.fullmatch(name) or method not in METHODS:
                raise LoadError(f"Invalid API {name}")
            if name in self.operations:
                raise LoadError(f"DRUN-API-002 Duplicate API {name} at {file} {path}")
            bundle = Bundle(self.read, file)
            if manual:
                op = dict(
                    op,
                    parameters=[
                        dict(v, name=n, **{"in": loc})
                        for loc, group in op.get("parameters", {}).items()
                        for n, v in group.items()
                    ],
                )
            bundle.files.add(source)
            expanded = bundle.expand(op, source)
            if not manual and "default_headers" in expanded:
                raise LoadError("Use default_headers only in manual assets")
            definition = normalize(expanded, doc, bundle.expand(common, source), swagger)
            api = Operation(
                name,
                method.upper(),
                path,
                file,
                dialect,
                definition,
                bundle.refs,
                bundle.files,
            )
            self.check_paths(api)
            if not manual and not definition["responses"]:
                raise LoadError(f"Missing responses for {name}")
            self.operations[name] = api

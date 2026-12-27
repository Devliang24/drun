"""Only catalog identifiers and observed declared fields enter coverage snapshots."""

from __future__ import annotations

import json
import re
import time
from collections import defaultdict

from drun.api.catalog import digest
from drun.loader.collector import discover
from drun.planning.impact import Index
from drun.tasks.history import ROOT
from drun.utils.errors import LoadError

ABSENT = object()


def leaves(schema, refs, value=ABSENT, prefix="$", stack=(), observed=False):
    """Only count statically addressable paths. Never infer coverage of alternative branches."""
    if not isinstance(schema, dict) or len(stack) > 36 or observed and value is ABSENT:
        return
    if "$ref" in schema:
        key = schema["$ref"].split("/")[-1]
        if key not in stack:
            yield from leaves(refs[key], refs, value, prefix, (*stack, key), observed)
        return
    if "properties" in schema:
        for k, sub in schema["properties"].items():
            v = value.get(k, ABSENT) if isinstance(value, dict) else ABSENT
            yield from leaves(sub, refs, v, prefix + "." + k, stack, observed)
    elif "items" in schema:
        for v in value if observed and isinstance(value, list) else [ABSENT]:
            yield from leaves(schema["items"], refs, v, prefix + "[]", stack, observed)
    elif "allOf" in schema:
        for sub in schema["allOf"]:
            yield from leaves(sub, refs, value, prefix, stack, observed)
    elif not ("oneOf" in schema or "anyOf" in schema):
        yield prefix


def fields(op):
    for key, response in op.definition["responses"].items():
        for mime, node in response.get("content", {}).items():
            if "schema" in node:
                for field in leaves(node["schema"], op.refs):
                    yield f"{key}:{mime.lower()}:{field}"


def body_fields(op):
    for node in op.definition["requestBody"].get("content", {}).values():
        schema = node.get("schema")
        if isinstance(schema, dict) and "$ref" in schema:
            schema = op.refs[schema["$ref"].split("/")[-1]]
        if isinstance(schema, dict):
            for key in schema.get("properties", {}):
                yield key, key in schema.get("required", [])


def observe(op, validation, request, response):
    from drun.contracts.validation import media

    status = str(response.get("status_code"))
    key = next(
        (s for s in (status, status[:1] + "XX", "default") if s in op.definition["responses"]), None
    )
    if not key:
        return []
    mime = validation.get("media_type")
    node = op.definition["responses"].get(key, {}).get("content", {})
    schema = next((n["schema"] for k, n in node.items() if k.lower() == mime and "schema" in n), None)
    paths = set()
    if not mime:
        mime, entry = media(
            node, response.get("content_type") or response.get("headers", {}).get("content-type")
        )
        schema = entry.get("schema")
    if schema and response.get("body") is not None:
        paths = {
            f"{key}:{mime}:{p}" for p in leaves(schema, op.refs, response.get("body"), observed=True)
        }
    return sorted(paths)


def universe(cat):
    sets = defaultdict(set)
    for key, op in cat.operations.items():
        sets["apis"].add(key)
        for loc, params in op.definition["parameters"].items():
            for k, p in params.items():
                name = key + ":" + loc + "/" + k
                sets["parameters"].add(name)
                if p.get("required") or loc == "path":
                    sets["required"].add(name)
        for k, required in body_fields(op):
            sets["parameters"].add(key + ":body/" + k)
            if required:
                sets["required"].add(key + ":body/" + k)
        for status in op.definition["responses"]:
            sets["statuses"].add(key + ":" + status)
        sets["fields"].update(key + ":" + f for f in fields(op))
    return sets


def metric(hit, scope):
    hit = set(hit) & set(scope)
    return dict(
        count=len(hit),
        total=len(scope),
        percent=round(100 * len(hit) / len(scope), 2) if scope else None,
        missing=sorted(set(scope) - hit),
    )


def design(cat, path):
    index = Index(cat)
    rows = [row for file in discover([path]) for row in index.entries(file)]

    def ids(mode):
        return {r["api_id"] for r in rows if r["mode"] == mode}

    return dict(
        design=metric(ids("explicit"), cat.operations),
        inferred=sorted(ids("inferred")),
        invalid=sorted(ids("invalid")),
        unknown=sum(r["mode"] == "unknown" for r in rows),
        scope=path,
    )


def walk(steps):
    for step in steps:
        # The last failure may be included in attempts. Set union deduplicates it.
        # A failed last attempt is the final StepResult, not a second observation.
        yield from walk([s for s in step.attempts if s.attempt != step.attempt or step.attempt is None])
        yield from walk(step.sub_steps)
        if step.contract:
            yield step


def collect(cat, results):
    hit = defaultdict(set)
    unknown = 0
    for case in results:
        for step in walk(case.steps):
            rec = step.contract
            key = rec["api_id"]
            if key not in cat.operations:
                continue
            if rec.get("sent") is None:
                unknown += 1
            if not rec.get("sent"):
                continue
            hit["sent"].add(key)
            if step.response.get("status_code"):
                hit["received"].add(key)
            prefix = key + ":"
            op = cat.operations[key]
            body = step.request.get("body")
            if isinstance(body, dict):
                for k, _ in body_fields(op):
                    if k in body:
                        hit["parameters"].add(prefix + "body/" + k)
            for loc, group in op.definition["parameters"].items():
                for param in group:
                    if loc == "path" or loc == "query" and param in (step.request.get("params") or {}):
                        hit["parameters"].add(prefix + loc + "/" + param)
            for code in [
                step.response.get("status_code"),
                *(p["status"] for p in step.response.get("polls", [])),
            ]:
                if code:
                    branch = next(
                        (
                            s
                            for s in (str(code), str(code)[0] + "XX", "default")
                            if s in op.definition["responses"]
                        ),
                        None,
                    )
                    if branch:
                        hit["statuses"].add(prefix + branch)
            for value in rec["request"]["checked"]:
                hit["parameters"].add(prefix + value)
            for v in rec["request"]["violations"]:
                if (
                    v.get("expected")
                    and v["keyword"] == "required"
                    and step.status == "passed"
                    and any(c.check == "status_code" and c.passed for c in step.checks)
                ):
                    hit["negative"].add(prefix + v["location"] + v["path"])
            response = rec.get("response", {})
            for obs in [response, *rec.get("polls", [])]:
                if obs.get("matched_status"):
                    hit["statuses"].add(prefix + obs["matched_status"])
            hit["observed"].update(prefix + f for f in rec.get("fields", []))
            if any(obs.get("status") != "passed" for obs in [response, *rec.get("polls", [])]):
                hit["incomplete_contract"].add(key)
            if step.status != "passed" or not step.checks:
                hit["incomplete_checks"].add(key)
            if response.get("status") == "passed":
                hit["contract"].add(key)
                hit["fields"].update(prefix + f for f in rec.get("fields", []))
            if step.status == "passed" and step.checks:
                hit["passed"].add(key)
            for check in step.checks:
                if not re.fullmatch(r"\$(?:\.[\w-]+|\[\d+\])*", check.check):
                    continue
                field = re.sub(r"\[\d+\]", "[]", check.check)
                for f in rec.get("fields", []):
                    if f.endswith(":" + field):
                        hit["assertions"].add(prefix + f)
    return {k: sorted(v) for k, v in hit.items()}, unknown


def summarize(scope, hit, unknown):
    hit = {
        **hit,
        "contract": set(hit.get("contract", [])) - set(hit.get("incomplete_contract", [])),
        "passed": set(hit.get("passed", [])) - set(hit.get("incomplete_checks", [])),
    }
    out = {
        m: metric(hit.get(m, []), scope.get(group, []))
        for group, metrics in [
            ("apis", ["sent", "received", "contract", "passed"]),
            ("parameters", ["parameters"]),
            ("required", ["negative"]),
            ("statuses", ["statuses"]),
            ("fields", ["observed", "fields", "assertions"]),
            ("changed", ["changed"]),
            ("breaking", ["verified_breaking"]),
        ]
        for m in metrics
    }
    return dict(metrics=out, unknown=unknown)


def record(cat, plan, results, journal, changes=None):
    from drun.api.storage import atomic

    hit, unknown = collect(cat, results)
    scope = universe(cat)
    for c in changes or []:
        key = c["api_id"]
        if c["risk"] == "documentation":
            continue
        scope["changed"].add(key)
        if c["risk"] == "breaking":
            scope["breaking"].add(key + ":" + c["field"])
    hit["changed"] = sorted(scope["changed"].intersection(hit.get("sent", [])))
    # High risk changes require both a strict observation and a targeted passing assertion.
    verified = set()
    for case in results:
        for st in walk(case.steps):
            rec = st.contract
            if (
                st.status != "passed"
                or not rec.get("sent")
                or not all(
                    rec.get(side, {}).get("mode") == "strict" and rec[side]["status"] == "passed"
                    for side in ("request", "response")
                )
            ):
                continue
            for change in changes or []:
                if change["api_id"] != rec["api_id"]:
                    continue
                path = change["field"]
                explicit = rec.get("verifies", {}).get(path)
                if any(
                    c.passed
                    and (
                        (explicit and explicit == c.assertion_id)
                        or (not explicit and path in ("/method", "/path") and c.check == "status_code")
                    )
                    for c in st.checks
                ):
                    verified.add(rec["api_id"] + ":" + path)
    hit["verified_breaking"] = sorted(verified)
    scope = {k: sorted(v) for k, v in scope.items()}
    group = digest(
        [
            plan.environment_id,
            plan.base,
            plan.env,
            sorted(str(c.config.base_url) for c, _, _ in plan.groups),
            cat.read.hashes,
            scope,
        ]
    )
    if journal:
        atomic(
            journal.folder / "coverage.json",
            json.dumps(
                dict(version=1, group=group, scope=scope, hit=hit, unknown=unknown, time=time.time())
            ),
        )
    return summarize(scope, hit, unknown)


def load(run):
    if not re.fullmatch("[a-f0-9]{32}", run):
        raise LoadError("Invalid run ID")
    file = ROOT / run / "coverage.json"
    if not file.is_file():
        raise LoadError("DRUN-COVERAGE-001 No coverage snapshot for run")
    return json.loads(file.read_bytes())


def reports(run, since):
    if bool(run) == bool(since):
        raise LoadError("Choose --run or --since")
    if run:
        r = load(run)
        return summarize(r["scope"], r["hit"], r["unknown"])
    match = re.fullmatch(r"([1-9]\d*)([dhm])", since)
    if not match:
        raise LoadError("Expected duration such as 7d")
    start = time.time() - int(match[1]) * dict(d=86400, h=3600, m=60)[match[2]]
    groups = {}
    for file in ROOT.glob("*/coverage.json"):
        data = load(file.parent.name)
        if data["time"] < start:
            continue
        bucket = groups.setdefault(
            data["group"], dict(scope=data["scope"], hit=defaultdict(set), unknown=0)
        )
        bucket["unknown"] += data["unknown"]
        for k, values in data["hit"].items():
            bucket["hit"][k].update(values)
    return {k: summarize(**v) for k, v in groups.items()}

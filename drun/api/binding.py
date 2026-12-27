"""Resolve an API once per invocation. Never send metadata to the transport."""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

from drun.api.catalog import CATALOG, Catalog, Operation, root_for
from drun.utils.errors import LoadError

catalogs = ContextVar("catalogs", default=None)
policy_override = ContextVar("contract_override", default=None)


def load_catalog(path):
    root = root_for(path)
    cache = catalogs.get()
    if cache is None:
        return Catalog(root)
    if root not in cache:
        cache[root] = Catalog(root)
    return cache[root]


def exclude_assets(paths, root):
    base = root_for(root)
    if not (base / CATALOG).is_file():
        return paths
    try:
        cat = load_catalog(base)
    except LoadError:
        # A broken optional catalog must not block unrelated inline cases.
        return [p for p in paths if p.resolve() != base / CATALOG]
    assets = {base / f for f in cat.read.docs}
    return [p for p in paths if p.resolve() not in assets]


@dataclass
class Binding:
    op: Operation
    values: dict | None
    policy: dict

    def signature(self):
        return [1, self.op.id, self.op.fingerprint, self.values, self.policy]

    def match(self, path):
        pattern = re.sub(r"\\\{[^{}]+\\\}", r"([^/]+)", re.escape(self.op.path))
        match = re.fullmatch(pattern, urlsplit(path).path)
        if not match:
            raise LoadError(f"Path mismatch for {self.op.id}")
        return dict(zip(re.findall(r"{([^{}]+)}", self.op.path), map(unquote, match.groups())))

    def render(self, path, render, preview=False):
        if self.values is None:
            if not preview or not dynamic(path):
                self.match(path)
            return path
        args = render(self.values)

        def encode(m):
            key = m[1]
            value = args[key]
            if preview and dynamic(value):
                return str(value)
            if not isinstance(value, (int, str, float)) or str(value) in (
                "",
                ".",
                "..",
            ):
                raise LoadError(f"Invalid path parameter {key}")
            return quote(str(value), safe="")

        return re.sub(r"{([^{}]+)}", encode, self.op.path)


def dynamic(value):
    if isinstance(value, dict):
        return any(dynamic(v) for v in value.values())
    if isinstance(value, list):
        return any(dynamic(v) for v in value)
    return isinstance(value, str) and ("$" in value or "{{" in value)


def expand(step, path, defaults):
    if "binding" in step:
        raise LoadError("binding is internal")
    req = dict(step.get("request") or {})
    policy = step.pop("contract", {})
    if not isinstance(policy, dict) or not isinstance(defaults, dict):
        raise LoadError("Expected contract mapping")
    ref = req.pop("api", None)
    link = policy.get("api")
    if ref is None and link is None:
        if policy:
            raise LoadError("contract requires request.api or contract.api")
        return
    if not req and not ref or (link and ref and ref != link) or not isinstance(ref or link, str):
        raise LoadError("Conflicting or missing API reference")
    cat = load_catalog(path)
    op = cat.get(ref or link)
    values = None
    if ref:
        if "method" in req or "path" in req:
            raise LoadError("request.api excludes method/path")
        values = req.pop("path_params", {})
        if not isinstance(values, dict) or set(values) != set(
            op.definition["parameters"].get("path", {})
        ):
            raise LoadError(f"DRUN-API-003 Incorrect path_params for {op.id}")
        req.update(method=op.method, path=op.path)
        if op.definition.get("default_headers"):
            headers = {
                k.lower(): (k, v)
                for group in (op.definition["default_headers"], req.get("headers") or {})
                for k, v in group.items()
            }
            req["headers"] = dict(headers.values())
    elif req.get("method", "").upper() != op.method:
        raise LoadError(f"Method mismatch for {op.id}")
    if not isinstance(policy.get("expect_violations", []), list):
        raise LoadError("Expected list of violations")
    rules = {
        "request": "warn",
        "response": "warn",
        "poll_scope": "final",
        **cat.defaults,
        **defaults,
        **policy,
    }
    rules.pop("api", None)
    if policy_override.get():
        rules.update(request=policy_override.get(), response=policy_override.get())
    for k in ("request", "response"):
        if rules[k] is False:
            rules[k] = "off"
        if rules[k] not in ("off", "warn", "strict"):
            raise LoadError(f"Invalid contract.{k}")
    if rules["poll_scope"] not in ("each", "final") or set(rules) - {
        "poll_scope",
        "request",
        "response",
        "verifies",
        "expect_violations",
        "stream",
    }:
        raise LoadError("Invalid contract policy")
    checks = rules.get("verifies", {})
    if not isinstance(checks, dict) or any(
        not isinstance(p, str) or not p.startswith("/") or not isinstance(i, str) or not i
        for p, i in checks.items()
    ):
        raise LoadError("contract.verifies expects change pointers mapped to assertion IDs")
    if "stream" in rules:
        from dataclasses import replace

        from drun.api.catalog import Bundle

        if (
            not req.get("stream")
            or not isinstance(rules["stream"], dict)
            or not isinstance(rules["stream"].get("events"), dict)
        ):
            raise LoadError("Expected stream.events on a streaming request")
        bundle = Bundle(cat.read, CATALOG)
        bundle.targets = {("base", k): k for k in op.refs}
        rules["stream"] = bundle.expand(rules["stream"], "case.yaml")
        op = replace(op, refs={**op.refs, **bundle.refs}, files=op.files | bundle.files)
    binding = Binding(op, values, rules)
    binding.render(req.get("path", ""), lambda x: x, True)
    from drun.contracts.validation import preflight

    preflight(binding)
    step.update(request=req, binding=binding)


def preview_path(step, variables, env):
    from drun.planning.planner import static_render

    render = lambda v: static_render(v, variables, env)
    path = render(step.request.path)
    return step.binding.render(path, render, True) if step.binding else path

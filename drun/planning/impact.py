"""Resolve caller chains without executing templates, functions or HTTP."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from drun.api.binding import dynamic, load_catalog
from drun.api.catalog import CATALOG, root_for
from drun.contracts.diff import baseline, compare
from drun.loader.collector import discover, resolve_invoke_path
from drun.loader.yaml_loader import _parse_yaml_document
from drun.utils.errors import LoadError


def identify(req, cat):
    path = req.get("path", "")
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or dynamic(path):
        return None
    actual = urlsplit(path).path
    candidates = []
    for op in cat.operations.values():
        if req.get("method", "").upper() != op.method:
            continue
        if re.fullmatch(re.sub(r"\\\{[^{}]+\\\}", r"[^/]+", re.escape(op.path)), actual):
            candidates.append(op)
    exact = [op for op in candidates if op.path == actual]
    found = exact or candidates
    return found[0].id if len(found) == 1 else None


class Index:
    def __init__(self, cat):
        self.cat = cat
        self.cache = {}

    def entries(self, file, stack=()):
        file = Path(file).resolve()
        if file in stack:
            raise LoadError(f"Invoke cycle at {file}")
        if file in self.cache:
            return self.cache[file]
        if not file.is_relative_to(self.cat.root):
            raise LoadError("Case outside catalog scope")
        doc = _parse_yaml_document(file)[2]
        if not isinstance(doc, dict):
            raise LoadError(f"Invalid case {file.name}")
        rows = []
        name = file.relative_to(self.cat.root).as_posix()
        for i, s in enumerate(doc.get("steps") or doc.get("caseflow") or [], 1):
            if s.get("invoke"):
                child = resolve_invoke_path(s["invoke"], self.cat.root)
                if not child:
                    raise LoadError(f"DRUN-IMPACT-002 Missing invoke at {name}")
                for row in self.entries(child, (*stack, file)):
                    rows.append({**row, "chain": [name, *row["chain"]]})
            elif "request" in s:
                req = s["request"]
                ref = req.get("api") or (s.get("contract") or {}).get("api")
                api = self.cat.aliases.get(ref, ref) if ref else identify(req, self.cat)
                mode = (
                    ("explicit" if api in self.cat.operations else "invalid")
                    if ref
                    else "inferred"
                    if api
                    else "unknown"
                )
                rows.append(
                    dict(
                        api_id=api,
                        reference=ref,
                        mode=mode,
                        chain=[name],
                        step=s.get("id") or f"S{i}",
                        dynamic=dynamic(req),
                        request=req,
                        checks=s.get("check", []),
                        policy=s.get("contract", {}),
                    )
                )
        self.cache[file] = rows
        return rows


def analyze(path, ref):
    cat = load_catalog(Path(path))
    before = baseline(cat.root, ref)
    changes = compare(before, cat)
    keys = {c["api_id"] for c in changes if c["risk"] != "documentation"}
    index = Index(cat)
    cases = []
    covered = set()
    for file in discover([path]):
        for row in index.entries(file):
            api = row["api_id"]
            if (
                api not in keys
                and row["reference"] not in keys
                and row["mode"] not in ("unknown", "invalid")
            ):
                if row["mode"] != "inferred" or identify(row["request"], before) not in keys:
                    continue
            state = {"invalid": "invalid", "unknown": "unknown", "inferred": "potentially_impacted"}.get(
                row["mode"],
                "potentially_impacted"
                if row["dynamic"] or row["policy"].get("expect_violations")
                else "impacted",
            )
            if not keys and state == "unknown":
                continue
            if row["mode"] == "explicit":
                covered.add(api)
            reasons = [c for c in changes if c["api_id"] in (api, row["reference"])]
            missing = []
            if (
                api in cat.operations
                and not row["dynamic"]
                and not row["policy"].get("expect_violations")
            ):
                binding = cat.get(api)
                params = binding.definition["parameters"]
                for k, p in params.get("query", {}).items():
                    if (
                        p.get("required")
                        and k not in (row["request"].get("params") or {})
                        and "?" not in row["request"].get("path", "")
                    ):
                        missing.append("query/" + k)
                for change in reasons:
                    if (
                        change["reason"] == "added"
                        and "/schema/required/" in change["field"]
                        and change["field"].startswith("/requestBody/")
                    ):
                        key = change["field"].split("/")[-1]
                        body = row["request"].get("body")
                        if isinstance(body, dict) and key not in body:
                            missing.append("body/" + key)
            cases.append(
                dict(
                    file=str(file),
                    api_id=api,
                    step=row["step"],
                    status=state,
                    missing=missing,
                    dependency_path=row["chain"],
                    changes=reasons,
                )
            )
    return dict(
        changes=changes,
        cases=cases,
        uncovered=sorted(keys - covered),
        unknown=sum(c["status"] == "unknown" for c in cases),
    )


def select(path, ref, reasons, preview):
    report = analyze(path, ref)
    files = {}
    for row in report["cases"]:
        if row["status"] == "unknown" and not preview:
            raise LoadError("DRUN-IMPACT-002 Unresolved targets; review api impact before execution")
        files.setdefault(row["file"], set()).add(row["api_id"] or "unknown")
    for f, ids in files.items():
        reasons[f] = "impact: " + ", ".join(sorted(ids))
    return list(map(Path, files)), report["changes"]


def asset_change(file, changed, recursive):
    if not changed:
        return
    root = root_for(file)
    if not (root / CATALOG).is_file():
        return
    cat = load_catalog(root)
    for row in Index(cat).entries(file):
        if not row["reference"] or (not recursive and len(row["chain"]) > 1):
            continue
        op = cat.operations.get(row["api_id"])
        if not op or any(root / p in changed for p in op.files | {CATALOG}):
            return f"api: {row['reference']}"

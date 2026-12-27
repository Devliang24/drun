"""Directional, conservative comparison. Unknown changes stay in the impact set."""

from __future__ import annotations

import subprocess
from pathlib import Path

from drun.api.catalog import Catalog
from drun.contracts.validation import pointer
from drun.utils.errors import LoadError


def baseline(root, ref):
    def git(*args):
        proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
        if proc.returncode:
            raise LoadError("DRUN-IMPACT-001 Cannot read baseline or referenced file")
        return proc.stdout

    commit = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    prefix = git("rev-parse", "--show-prefix").decode().strip()
    return Catalog(root, reader=lambda name: git("show", commit + ":" + prefix + name))


def standalone(file):
    p = Path(file).resolve()
    return Catalog(p.parent, dict(version=1, sources=[dict(path=p.name, namespace="api")]))


def differences(old, new):
    changes = []

    def add(parts, risk, reason):
        changes.append(dict(field=pointer(parts), risk=risk, reason=reason))

    def walk(a, b, parts, seen):
        response = parts[:1] == ("responses",)
        if len(parts) > 100:
            add(parts, "unknown", "depth_limit")
            return
        if isinstance(a, dict) and isinstance(b, dict):
            if (
                isinstance(a.get("$ref"), str)
                and isinstance(b.get("$ref"), str)
                and a["$ref"].startswith("#/$defs/")
                and b["$ref"].startswith("#/$defs/")
            ):
                pair = (a["$ref"], b["$ref"])
                if pair not in seen:
                    walk(
                        old.refs[pair[0].split("/")[-1]],
                        new.refs[pair[1].split("/")[-1]],
                        parts,
                        seen | {pair},
                    )
            for key in sorted(a.keys() | b.keys()):
                if key == "$ref" and key in a and key in b:
                    continue
                if key in ("description", "summary", "examples", "example", "externalDocs") and parts[
                    -1:
                ] not in [
                    ("properties",),
                    ("query",),
                    ("header",),
                    ("cookie",),
                    ("path",),
                    ("headers",),
                ]:
                    continue
                if key in a and key in b:
                    walk(a[key], b[key], (*parts, key), seen)
                elif key == "required" and isinstance(a.get(key, b.get(key)), list):
                    walk(a.get(key, []), b.get(key, []), (*parts, key), seen)
                else:
                    added = key in b
                    risk = "unknown"
                    if parts[-1:] == ("properties",):
                        if response:
                            risk = "potential" if added else "breaking"
                        else:
                            risk = "compatible" if added else "potential"
                    elif len(parts) == 2 and parts[0] == "parameters":
                        risk = (
                            ("breaking" if b[key].get("required") else "compatible")
                            if added
                            else "potential"
                        )
                    elif parts == ("responses",):
                        risk = "potential" if added else "breaking"
                    elif key == "requestBody" and (b.get(key) or {}).get("required"):
                        risk = "breaking"
                    elif key == "required":
                        risk = "breaking" if bool(b.get(key)) != response else "compatible"
                    add((*parts, key), risk, "added" if added else "removed")
        elif a != b:
            key = parts[-1]
            if (
                key in ("required", "enum")
                and isinstance(a, list)
                and isinstance(b, list)
                and all(isinstance(x, str) for x in a + b)
            ):
                for val in sorted(set(a) ^ set(b)):
                    added = val in b
                    breaking = added != response if key == "required" else added == response
                    add(
                        (*parts, val),
                        ("potential" if key == "enum" and response else "breaking")
                        if breaking
                        else "compatible",
                        "added" if added else "removed",
                    )
            else:
                risk = "breaking" if key in ("method", "path", "type") else "unknown"
                if key == "required":
                    risk = "breaking" if bool(b) != response else "compatible"
                add(parts, risk, "modified")

    walk(
        dict(old.definition, method=old.method, path=old.path),
        dict(new.definition, method=new.method, path=new.path),
        (),
        set(),
    )
    if old.dialect != new.dialect:
        add(("dialect",), "unknown", "dialect_changed")
    return changes


def compare(before, after):
    changes = []
    for key in sorted(before.operations.keys() | after.operations.keys()):
        old = before.operations.get(key)
        new = after.operations.get(key)
        if not new or not old:
            similar = [
                a.id
                for a in (after if old else before).operations.values()
                if (a.method, a.path) == ((old or new).method, (old or new).path)
            ]
            changes.append(
                dict(
                    api_id=key,
                    field="",
                    risk="breaking" if old else "new",
                    reason="deleted" if old else "new",
                    possible_rename=similar,
                )
            )
        else:
            rows = differences(old, new)
            if not rows and old.fingerprint != new.fingerprint:
                rows = [dict(field="", risk="documentation", reason="annotation")]
            changes.extend(dict(api_id=key, **r) for r in rows)
    for alias in sorted(set(before.aliases) | set(after.aliases)):
        if before.aliases.get(alias) != after.aliases.get(alias):
            changes.append(dict(api_id=alias, risk="potential", field="", reason="alias_changed"))
    if before.defaults != after.defaults:
        changes.extend(
            dict(api_id=k, risk="potential", field="", reason="policy_changed") for k in after.operations
        )
    return changes

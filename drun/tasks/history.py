"""Append-only attempts. Only a final result can replace an in-flight mark."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import threading
from uuid import uuid4

from drun.utils.errors import LoadError
from drun.tasks.replay import children, decide, policies

ROOT = Path(".drun/runs")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def identity(row):
    case, meta, index, _ = row
    key = case.config.id or f"{meta.get('file')}:{case.config.name}"
    return f"{key}#{index}"


def input_digests(plan):
    from drun.loader.hooks import find_hooks
    from drun.loader.parameters import _resolve_csv_path

    dependencies = {}
    definitions = []

    def visit(case, source, stack=()):
        if source in stack:
            raise LoadError("Cyclic invoke dependency")
        definitions.append((case.model_dump(), str(source)))
        for index, step in enumerate(case.steps):
            if step.binding:
                definitions.append((index, step.binding.signature()))
        if not source:
            return
        for step in case.steps:
            if step.invoke:
                target, selected = children(step, source)
                dependencies[str(target)] = digest(target.read_bytes())
                for child in selected:
                    visit(child, target, (*stack, source))
        hook = find_hooks(source)
        if hook:
            dependencies[str(hook)] = digest(hook.read_bytes())
        for spec in case.parameters or []:
            csv = spec.get("csv") if isinstance(spec, dict) else None
            name = csv.get("path") if isinstance(csv, dict) else csv
            if isinstance(name, str):
                path = _resolve_csv_path(name, source)
                dependencies[str(path)] = digest(path.read_bytes())

    for case, meta, _ in plan.groups:
        visit(case, Path(meta["file"]).resolve() if meta.get("file") else None)
    params = [rows for _, _, rows in plan.groups]
    references = str([definitions, params, plan.overrides, plan.env])
    used = {name: os.getenv(name) for name in re.findall(r"ENV\(\s*['\"]?(\w+)", references)}
    return dict(cases=digest(definitions), parameters=digest([params, plan.overrides]),
                dependencies=digest(dependencies),
                environment=digest([plan.base, plan.env, used, plan.environment_id]))


def fingerprint(plan):
    return digest(input_digests(plan))


def inspect_run(run_id: str) -> dict:
    if not isinstance(run_id, str) or not re.fullmatch("[a-f0-9]{32}", run_id):
        raise LoadError("Invalid run id")
    folder = ROOT / run_id
    try:
        data = json.loads((folder / "manifest.json").read_text())
        results = {key: {"status": "not_started"} for key in data["instances"]}
        if data["run_id"] != run_id or len(results) != len(data["instances"]):
            raise ValueError("Inconsistent manifest")
        for line in (folder / "events.jsonl").read_text().splitlines():
            event = json.loads(line)
            key = event["instance"]
            if key not in results or event["status"] not in {"unknown_outcome", "passed", "skipped", "failed"}:
                raise ValueError("Invalid journal event")
            if "checkpoint" in event:
                if results[key]["status"] != "unknown_outcome" or event["status"] != "unknown_outcome":
                    raise ValueError("Unexpected step receipt")
                results[key].setdefault("steps", []).extend(event["checkpoint"])
            else:
                results[key] = event
        counts = Counter(event["status"] for event in results.values())
        summary = {k: counts[k] for k in ("passed", "failed", "skipped", "unknown_outcome", "not_started")}
        summary.update(planned=len(results), total=len(results)-counts["not_started"]-counts["unknown_outcome"])
        plans = data.pop("replay_plans", {})
        decisions = {key: decide(plans.get(key), event, replay=bool(data.get("parent"))) for key, event in results.items()}
        return dict(data, results=results, summary=summary, decisions=decisions,
                    step_ids={k: list(plan) for k, plan in plans.items()})
    except (ValueError, KeyError, OSError, TypeError, AttributeError) as e:
        raise LoadError("Run unavailable or incomplete. Check the original receipts.") from e


def compare_runs(left: str, right: str) -> dict:
    a, b = (inspect_run(i)["results"] for i in (left, right))
    result = dict(new_failures=[], recovered=[], persistent_failures=[], changes={})
    for key in sorted(a.keys() | b.keys()):
        before = a.get(key, {}).get("status")
        after = b.get(key, {}).get("status")
        if before != after:
            result["changes"][key] = [before, after]
        if after == "failed":
            group = "persistent_failures" if before == "failed" else "new_failures"
            result[group].append(key)
        elif before == "failed" and after == "passed":
            result["recovered"].append(key)
    return result


def independent(rows):
    return all(not (case.setup_hooks or case.teardown_hooks or case.suite_setup_hooks or case.suite_teardown_hooks)
               and all(s.request and s.request.method.upper() in ("GET", "HEAD")
                       and not (s.extract or s.export or s.response or s.setup_hooks or s.teardown_hooks)
                       for s in case.steps) for case, *_ in rows)


def _receipt_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:_-]{0,179}", value):
        return None
    if value.lower().startswith(("sk-", "glpat-", "eyj", "ghp_")):
        return None
    return value


def _step_receipt(step):
    """Keep correlation metadata, never transport payloads, error text or extracts."""
    item = dict(id=step.step_id, actor=step.actor, status=step.status, category=step.category,
                request_id=_receipt_id(step.response.get("request_id")),
                trace_id=_receipt_id(step.response.get("trace_id")),
                attempt=step.attempt, failed=[c.assertion_id for c in step.checks if not c.passed])
    if step.sub_steps:
        item["children"] = [_step_receipt(child) for child in step.sub_steps]
    return item


class Journal:
    def __init__(self, plan, rows, *, resume=None, rerun=None, instance=None):
        self.lock = threading.Lock()
        self.run_id = uuid4().hex
        inputs = input_digests(plan)
        self.plan_id = digest(inputs)
        self.rows = rows
        if len(set(map(identity, rows))) != len(rows):
            raise LoadError("Ambiguous instances. Assign distinct config.id values.")
        cache = {}
        plans = {}
        for row in rows:
            case, meta, *_ = row
            if id(case) not in cache:
                cache[id(case)] = policies(case, meta.get("file") or ".")
            plans[identity(row)] = cache[id(case)]
        parent = resume or rerun
        self.selection = {}
        self.parent = parent
        if parent:
            old = inspect_run(parent)
            if old["plan_id"] != self.plan_id:
                changed = [key for key in inputs if old.get("inputs", {}).get(key) != inputs[key]]
                raise LoadError("Inputs or environment changed: " + ", ".join(changed) + ". Review a fresh plan.")
            status = "not_started" if resume else "failed"
            self.rows = []
            for row in rows:
                key = identity(row)
                if instance is not None and key != instance:
                    continue
                receipt = old["results"].get(key)
                if not receipt or receipt["status"] != status:
                    continue
                if key not in old["step_ids"]:
                    raise LoadError("No replay policy for original run. Review a fresh plan.")
                policy = plans[key]
                # A replay of a replay can never expand back to omitted writes.
                scope = old.get("selection", {}).get(key)
                if scope is not None:
                    policy = {k: v for k, v in policy.items() if k in scope}
                decision = decide(policy, receipt, replay=scope is not None)
                if decision["action"] not in ("resume", "rerun"):
                    raise LoadError(f"Replay blocked for {key}: {decision['reason']}. Review original receipts.")
                selected = decision["steps"]
                self.selection[key] = selected
                plans[key] = {k: policy[k] for k in selected}
                case, meta, index, params = row
                steps = [s for i, s in enumerate(case.steps, 1) if (s.id or f"S{i}") in selected]
                self.rows.append((case.model_copy(update={"steps": steps}), meta, index, params))
            if not self.rows:
                raise LoadError("No eligible read-only instances. Review original receipts.")
        self.folder = ROOT / self.run_id
        self.folder.mkdir(mode=0o700, parents=True)
        self.events = self.folder / "events.jsonl"
        self.events.touch(mode=0o600, exist_ok=False)
        manifest = dict(run_id=self.run_id, parent=parent, plan_id=self.plan_id, inputs=inputs,
                        operation="resume" if resume else "rerun" if rerun else "record",
                        selection=self.selection, replay_plans={identity(r): plans[identity(r)] for r in self.rows},
                        instances=list(map(identity, self.rows)))
        temp = self.folder / ".creating"
        temp.write_text(json.dumps(manifest, ensure_ascii=False))
        temp.replace(self.folder / "manifest.json")

    def mark(self, row, result=None):
        value = dict(instance=identity(row), status="unknown_outcome")
        if result is not None:
            value.update(status=result.status, duration_ms=result.duration_ms,
                         steps=[_step_receipt(s) for s in result.steps])
        self._append(value)

    def checkpoint(self, row, steps):
        self._append(dict(instance=identity(row), status="unknown_outcome",
                          checkpoint=[_step_receipt(s) for s in steps]))

    def _append(self, value):
        with self.lock, self.events.open("a") as stream:
            stream.write(json.dumps(value) + "\n")
            stream.flush()
            os.fsync(stream.fileno())


def prune(days: int, delete: bool) -> dict:
    """Only remove completed journals with exactly the two files we own."""
    import time
    cutoff = time.time() - days * 86400
    eligible = []
    parents = {}
    if ROOT.is_symlink() or ROOT.parent.is_symlink():
        raise LoadError("Refusing a linked history directory")
    for manifest in ROOT.glob("*/manifest.json"):
        folder = manifest.parent
        if folder.is_symlink() or {p.name for p in folder.iterdir()} != {"events.jsonl", "manifest.json"}:
            continue
        events = folder / "events.jsonl"
        if events.is_symlink() or manifest.is_symlink():
            continue
        run = inspect_run(folder.name)
        parents[folder.name] = run.get("parent")
        if events.stat().st_mtime >= cutoff:
            continue
        if not all(v["status"] in ("passed", "failed", "skipped") for v in run["results"].values()):
            continue
        eligible.append(folder.name)
    # Retaining a child also retains the receipts it needs for handoff.
    protected = set(parents).difference(eligible)
    todo = list(protected)
    while todo:
        parent = parents.get(todo.pop())
        if parent and parent not in protected:
            protected.add(parent)
            todo.append(parent)
    eligible = [key for key in eligible if key not in protected]
    if delete:
        for key in eligible:
            folder = ROOT / key
            (folder / "events.jsonl").unlink()
            (folder / "manifest.json").unlink()
            folder.rmdir()
    return {"deleted" if delete else "eligible": eligible}

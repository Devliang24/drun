"""Construct read-only replay slices without saving response bodies or extracted values."""
from __future__ import annotations

from pathlib import Path
import re

from drun.loader.collector import find_project_root, resolve_invoke_path
from drun.loader.hooks import find_hooks
from drun.loader.yaml_loader import load_yaml_file
from drun.utils.errors import LoadError
from drun.utils.env_writer import to_env_var_name


def children(step, source):
    target = resolve_invoke_path(step.invoke, find_project_root(source) or Path.cwd())
    if not target:
        raise LoadError(f"Missing invoke target {step.invoke}")
    target = Path(target).resolve()
    cases, _ = load_yaml_file(target)
    names = set(step.invoke_case_names or ([step.invoke_case_name] if step.invoke_case_name else []))
    selected = [case for case in cases if case.config.name in names] if names else cases[:1]
    if not selected or names.difference(case.config.name for case in selected):
        raise LoadError(f"Missing invoke selection in {target.name}")
    return target, selected


def policies(case, source, stack=(), exported=None):
    """Record only stable IDs and blockers. Always recalculate before dispatch."""
    source = Path(source).resolve()
    if source in stack:
        raise LoadError("Cyclic replay dependency")
    hooks = bool(find_hooks(source) or case.setup_hooks or case.teardown_hooks
                 or case.suite_setup_hooks or case.suite_teardown_hooks)
    result = {}
    producers = {}
    for index, step in enumerate(case.steps, 1):
        name = step.id or f"S{index}"
        reason = None
        child_exports = set()
        if hooks or step.setup_hooks or step.teardown_hooks:
            reason = "custom_hook"
        elif step.response or (step.export and not step.invoke):
            reason = "file_output"
        elif step.request:
            if step.request.method.upper() not in ("GET", "HEAD"):
                reason = "write_request"
            elif step.request.files:
                reason = "file_upload"
        elif step.invoke:
            target, selected = children(step, source)
            for child in selected:
                nested = policies(child, target, (*stack, source), child_exports)
                blocker = next((v["blocked"] for v in nested.values() if v["blocked"]), None)
                if blocker:
                    reason = "invoke_" + blocker
        elif step.sleep is None:
            reason = "unsupported_step"
        needs = step.depends_on
        if needs is not None:
            # Never skip a known producer when the target references its value.
            rendered = str(step.model_dump(exclude={"id", "name", "depends_on", "extract", "export"}))
            if step.binding:
                rendered += str(step.binding.values)
            names = set(re.findall(r"[a-zA-Z_][a-zA-Z_0-9]*", rendered)) if "$" in rendered or "{{" in rendered else set()
            needs = list(dict.fromkeys([*needs, *(v for k, v in producers.items() if k in names)]))
        result[name] = {"needs": needs, "blocked": reason}
        outputs = (step.export or child_exports) if step.invoke else step.extract
        if exported is not None:
            exported.update(outputs or ())
        for key in outputs or ():
            producers[key] = producers[to_env_var_name(key)] = name
    return result


def decide(policy, receipt, *, replay=False):
    """Default to rebuilding the entire session unless a dependency boundary is explicit."""
    status = receipt["status"]
    if status == "unknown_outcome":
        return {"action": "check_receipt", "reason": "unknown_outcome"}
    if status not in ("failed", "not_started"):
        return {"action": "none"}
    if not policy:
        return {"action": "review", "reason": "no_replay_plan"}
    action = "rerun" if status == "failed" else "resume"
    failed = {s.get("id") for s in receipt.get("steps", []) if s["status"] == "failed"}
    if failed and replay:
        # Fail-fast may have stopped at a prerequisite, before the original target.
        failed.update(set(policy).difference(s.get("id") for s in receipt.get("steps", [])))
    if failed.difference(policy):
        return {"action": "review", "reason": "unmapped_failure"}
    needed = set(policy)
    if failed and all(policy[k]["needs"] is not None for k in failed):
        needed = set(failed)
        keys = list(policy)
        for key in reversed(keys):
            if key in needed:
                deps = policy[key]["needs"]
                if deps is None:
                    # Undeclared dependencies may include cookies from earlier steps.
                    needed.update(keys[:keys.index(key)])
                    break
                needed.update(deps)
    for key, rule in policy.items():
        if key in needed and rule["blocked"]:
            return {"action": "review", "reason": rule["blocked"], "step": key}
    return {"action": action, "steps": [key for key in policy if key in needed]}

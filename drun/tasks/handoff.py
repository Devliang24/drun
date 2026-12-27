"""Read-only task handoff. A child only supersedes instances it actually started."""
from __future__ import annotations

from collections import Counter

from drun.tasks.history import inspect_run
from drun.utils.errors import LoadError


def handoff(run_id: str, instance: str | None = None) -> dict:
    lineage = []
    seen = set()
    current = run_id
    while current:
        if current in seen:
            raise LoadError("Cyclic run history")
        seen.add(current)
        run = inspect_run(current)
        if lineage and run["plan_id"] != lineage[0]["plan_id"]:
            raise LoadError("Run lineage references a different plan")
        lineage.append(run)
        current = run.get("parent")
    lineage.reverse()
    root = lineage[0]
    if instance is not None and instance not in root["results"]:
        raise LoadError("Unknown instance in run lineage")
    latest = {}
    evidence = []
    known_steps = {}
    for run in lineage:
        for key, event in run["results"].items():
            if key not in root["results"]:
                raise LoadError("Unknown instance in run lineage")
            if instance is not None and key != instance:
                continue
            if key in latest and event["status"] == "not_started":
                continue
            observed = known_steps.setdefault(key, {})
            for step in event.get("steps", []):
                observed[step.get("id")] = step["status"]
            decision = run["decisions"][key]
            latest[key] = dict(instance=key, run_id=run["run_id"], status=event["status"], **decision)
            for step in event.get("steps", []):
                if (instance is not None or step.get("status") == "failed"
                        or event["status"] == "unknown_outcome"):
                    evidence.append(dict(instance=key, run_id=run["run_id"], **step))
    counts = Counter(item["status"] for item in latest.values())
    incomplete = counts["unknown_outcome"] + counts["not_started"]
    pending = []
    for key, item in latest.items():
        expected = root.get("step_ids", {}).get(key, [])
        missing = [k for k in expected if k not in known_steps[key]]
        if item["status"] == "passed" and missing:
            item.update(action="review", reason="unobserved_steps", missing=missing)
        elif item["status"] == "passed" and any(v != "passed" for v in known_steps[key].values()):
            item.update(action="review", reason="unresolved_steps",
                        unresolved=[k for k, v in known_steps[key].items() if v != "passed"])
        if item["status"] == "skipped":
            item.update(action="review", reason="skipped")
        if item["action"] != "none":
            pending.append(item)
    return {
        "schema_version": "drun.handoff.v1",
        "run_id": run_id,
        "instance": instance,
        "root_run_id": root["run_id"],
        "plan_id": root["plan_id"],
        "lineage": [run["run_id"] for run in lineage],
        "execution": "incomplete" if incomplete else "finished",
        "outcome": "failed" if counts["failed"] else "review" if pending else "passed",
        "summary": dict(planned=len(latest), **{k: counts[k] for k in
                        ("passed", "failed", "skipped", "unknown_outcome", "not_started")}),
        "next_actions": pending,
        "evidence": evidence,
    }

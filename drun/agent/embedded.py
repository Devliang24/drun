"""Small read-only integration surface for host-owned authenticated transports."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from drun.loader.yaml_loader import load_yaml_file
from drun.runner.runner import Runner


def read_asset(path: Path):
    cases, _ = load_yaml_file(path)
    if len(cases) != 1:
        raise ValueError("Expected one read-only case")
    case = cases[0]
    if (not case.config.id or case.parameters or case.config.variables or case.config.headers
            or case.setup_hooks or case.teardown_hooks or len(case.steps) != 1):
        raise ValueError("Expected one static request")
    step = case.steps[0]
    if (not step.request or step.request.method != "GET" or not step.id or not step.checks
            or set(step.request.model_fields_set) - {"method", "path"}
            or step.model_fields_set - {"name", "id", "request", "checks", "source_file",
                                        "source_line", "check_source_lines", "actor"}
            or any(not c.id for c in step.checks) or "$" in step.request.path):
        raise ValueError("Only static GET with named checks is allowed")
    return case


def observe(path: Path, read: Callable[[str, str | None], dict]) -> dict:
    """The host supplies the actual response. No hook discovery or default HTTP fallback."""
    case = read_asset(path)

    class Transport:
        def request(self, request):
            return read(request["path"], case.steps[0].actor)

        def close(self):
            pass

    runner = Runner(log=None, reveal_secrets=False, client_factory=lambda _: Transport())
    result = runner.run_case(case, {}, {}, source=str(path))
    step = result.steps[0]
    if not step.checks or len(step.checks) != len(case.steps[0].checks):
        raise ValueError("Missing observations")
    return {"schema_version": "drun.agent.v1", "command": "run", "ok": True,
            "outcome": result.status, "error": None,
            "data": {"case_id": result.case_id, "step_id": step.step_id,
                     "checks": [item.model_dump() for item in step.checks]}}

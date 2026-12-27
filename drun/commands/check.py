from __future__ import annotations

from pathlib import Path
import json

import typer

from drun.commands.run_outputs import build_agent_error_json_text
from drun.loader.collector import AmbiguousTestTargetError, InvalidTestPathError, discover
from drun.loader.yaml_loader import collect_yaml_diagnostics, load_yaml_file
from drun.utils.errors import Diagnostic


MAX_DIAGNOSTICS_PER_FILE = 5


def _format_check_diagnostic(diag, *, indent: str = "  ") -> str:
    return "\n".join(f"{indent}{line}" if line else "" for line in diag.format().splitlines())


def _diagnostic_to_json(diag: Diagnostic) -> dict:
    return {
        "code": diag.code,
        "message": diag.message,
        "file": diag.file,
        "line": diag.line,
        "path": diag.path,
        "hint": diag.hint,
        "example": diag.example,
        "source_line": diag.source_line,
    }


def _build_check_json_envelope(
    *,
    ok_count: int,
    failed_count: int,
    errors: list[dict],
    previews=None,
) -> dict:
    return {
        "schema_version": "drun.agent.v1",
        "ok": True,
        "command": "check",
        "outcome": "failed" if failed_count else "passed",
        "data": {
            "ok": ok_count,
            "failed": failed_count,
            "errors": errors,
            **({"contracts": previews} if previews else {}),
        },
        "error": None,
    }


def run_check(path: str, *, json_output: bool = False, quiet: bool = False) -> None:
    try:
        files = discover([path])
    except (InvalidTestPathError, AmbiguousTestTargetError) as exc:
        if json_output:
            typer.echo(
                build_agent_error_json_text(
                    command="check",
                    error_type="target_error",
                    message=str(exc),
                )
            )
        else:
            typer.echo(str(exc))
        raise typer.Exit(code=2)
    if not files:
        if json_output:
            typer.echo(
                build_agent_error_json_text(
                    command="check",
                    error_type="target_error",
                    message=f"No YAML test files found at: {path}",
                )
            )
        else:
            typer.echo("No YAML test files found.")
        raise typer.Exit(code=2)

    def _check_steps_spacing(filepath: Path) -> tuple[bool, str | None]:
        try:
            text = Path(filepath).read_text(encoding="utf-8")
        except Exception as e:
            return False, f"read error: {e}"
        lines = text.splitlines()
        import re as _re

        i = 0
        while i < len(lines):
            m = _re.match(r"^(\s*)steps:\s*$", lines[i])
            if not m:
                i += 1
                continue
            base = len(m.group(1))
            # YAML permits a block sequence directly under "steps:" without
            # indentation. Derive the level from its first item so a nested
            # check list is never mistaken for additional steps.
            step_indent = None
            seen_first = False
            j = i + 1
            while j < len(lines):
                ln = lines[j]
                if ln.strip() and (len(ln) - len(ln.lstrip(" ")) <= base) and not ln.lstrip().startswith("-"):
                    break
                if step_indent is None and ln.lstrip().startswith("- "):
                    step_indent = len(ln) - len(ln.lstrip(" "))
                if step_indent is not None and ln.startswith(" " * step_indent + "- "):
                    if seen_first:
                        prev = lines[j - 1] if j - 1 >= 0 else ""
                        if prev.strip() != "":
                            return (
                                False,
                                f"steps spacing error near line {j + 1}: add a blank line between step items",
                            )
                    else:
                        seen_first = True
                j += 1
            i = j
        return True, None

    previews = []
    ok = 0
    failed = 0
    total_errors = 0
    json_errors: list[dict] = []
    for f in files:
        diagnostics = collect_yaml_diagnostics(Path(f))
        if not diagnostics:
            try:
                cases, meta = load_yaml_file(f)
                from drun.loader.parameters import expand_parameters
                from drun.planning.planner import ExecutionPlan
                groups = [(c, meta, expand_parameters(c.parameters, source_path=f)) for c in cases]
                plan = ExecutionPlan(groups, None, {}, {})
                plan.validate(preview=True)
                previews.extend(plan.contract_previews)
                spacing_ok, spacing_msg = _check_steps_spacing(Path(f))
                if not spacing_ok:
                    diagnostics = [
                        Diagnostic(
                            code="DRUN-YAML-014",
                            message="Invalid step spacing",
                            file=str(f),
                            hint=spacing_msg,
                            example=(
                                "steps:\n"
                                "  - name: First\n"
                                "    request:\n"
                                "      method: GET\n"
                                "      path: /one\n"
                                "\n"
                                "  - name: Second\n"
                                "    request:\n"
                                "      method: GET\n"
                                "      path: /two"
                            ),
                        )
                    ]
            except Exception as e:
                diag = getattr(e, "diagnostic", None)
                if diag is not None:
                    diagnostics = [diag]
                else:
                    diagnostics = [
                        Diagnostic(
                            code="DRUN-YAML-999",
                            message="Failed to load YAML",
                            file=str(f),
                            hint=str(e),
                        )
                    ]

        if diagnostics:
            failed += 1
            total_errors += len(diagnostics)
            if json_output:
                shown = diagnostics[:MAX_DIAGNOSTICS_PER_FILE]
                json_errors.extend(_diagnostic_to_json(diag) for diag in shown)
                continue
            typer.echo(f"FAIL {f}")
            shown = diagnostics[:MAX_DIAGNOSTICS_PER_FILE]
            for diag in shown:
                typer.echo(_format_check_diagnostic(diag))
            hidden_count = len(diagnostics) - len(shown)
            if hidden_count > 0:
                typer.echo(f"  ... {hidden_count} more diagnostic(s) hidden for this file")
            typer.echo("")
            continue

        ok += 1
        if not json_output:
            typer.echo(f"OK {f}")

    if json_output:
        typer.echo(
            json.dumps(
                _build_check_json_envelope(
                    ok_count=ok,
                    failed_count=failed,
                    errors=json_errors,
                    previews=previews,
                ),
                ensure_ascii=False,
                indent=2,
            )
        )
        if failed:
            raise typer.Exit(code=2)
        return

    if failed:
        typer.echo(
            f"Checked {len(files)} file(s): {ok} OK, {failed} failed, {total_errors} error(s)."
        )
        raise typer.Exit(code=2)

    typer.echo(f"Checked {len(files)} file(s): {ok} OK, 0 failed, 0 error(s).")

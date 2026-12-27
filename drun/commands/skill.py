"""Manage the official Drun skill independently of test execution."""

from __future__ import annotations

import json
import sys
from typing import Annotated

import typer

from drun.skills.bundle import load_bundle
from drun.skills.errors import SkillError
from drun.skills.manager import manage
from drun.skills.manifest import scan
from drun.skills.protocol import envelope, failure
from drun.skills.targets import targets

app = typer.Typer(
    no_args_is_help=True,
    help="Manage drun-usage offline. Agents: shared, codex, claude, opencode, pi, generic.",
)
Agent = Annotated[str | None, typer.Option("--agent", help="shared, codex, claude, opencode, pi or generic")]
Scope = Annotated[str | None, typer.Option("--scope", help="project or user")]
Root = Annotated[str | None, typer.Option("--project-root", help="Existing project directory")]
Dry = Annotated[bool, typer.Option("--dry-run", help="Show the plan without writing files")]
Json = Annotated[bool, typer.Option("--json", help="Emit drun.skill.v1 JSON")]


def execute(command, agent, scope, project_root, json_output, **options):
    data = error = None
    code = 0
    try:
        try:
            bundle = load_bundle()
        except (ValueError, OSError, RecursionError):
            raise SkillError(2) from None
        selected = targets(agent, scope, project_root)
        if command == "doctor":
            from drun import __version__
            from drun.skills.doctor import diagnose

            data = diagnose(bundle, selected, __version__)
            if data["errors"] or (options.get("strict") and data["warnings"]):
                raise SkillError(8, data=data, message="Doctor found issues. Review checks and repair hints.")
        elif command == "list":
            data = {"installations": [scan(t, bundle).describe() for t in selected]}
        else:
            data = manage(command, selected[0], bundle, agent=agent, **options)
    except (SkillError, OSError) as exc:
        err = exc if isinstance(exc, SkillError) else SkillError(6, exit_code=2)
        data, code = err.data, err.exit_code
        error = failure(err.number, str(err), data)
    except Exception:
        if not json_output:
            raise
        code = 2
        error = failure(13, "Operation failed. Inspect drun skill doctor.")
    if json_output:
        typer.echo(json.dumps(envelope(command, data, error)))
    else:
        if data:
            for check in data.get("checks", []):
                typer.echo(f"{check['level']}  {check['name']}  {check['detail']}  {check['hint']}".rstrip())
            for row in data.get("installations", [data]):
                typer.echo(
                    "  ".join(
                        [
                            row["scope"],
                            ",".join(row["agents"]),
                            row["status"],
                            row["version"] or "-",
                            row["path"],
                        ]
                    )
                )
                if row.get("action"):
                    typer.echo(("Plan: " if row["dry_run"] else "Result: ") + row["action"])
                for key, names in row.get("files", {}).items():
                    typer.echo(f"{key}: {len(names)}")
                for key in ("custom", "missing", "modified"):
                    if row[key]:
                        typer.echo(f"{key}: {json.dumps(row[key])}")
        if error:
            typer.echo(error["code"] + " " + error["message"], err=True)
    if code:
        raise typer.Exit(code)


@app.command()
def install(
    agent: Agent = "shared",
    scope: Scope = "project",
    project_root: Root = None,
    dry_run: Dry = False,
    json_output: Json = False,
    adopt: bool = typer.Option(False, "--adopt", help="Register an exact official manual copy"),
):
    """Install the bundled skill. Existing edits and unknown copies are protected."""
    execute("install", agent, scope, project_root, json_output, dry_run=dry_run, adopt=adopt)


@app.command()
def update(
    agent: Agent = "shared",
    scope: Scope = "project",
    project_root: Root = None,
    dry_run: Dry = False,
    json_output: Json = False,
    repair: bool = typer.Option(False, "--repair", help="Restore missing managed files"),
):
    """Update from this Drun installation without downloading or overwriting local edits."""
    execute("update", agent, scope, project_root, json_output, dry_run=dry_run, repair=repair)


def confirm_uninstall(info, changes):
    if not sys.stdin.isatty():
        return False
    typer.echo("Remove managed files only: " + json.dumps(changes["removed"]))
    return typer.confirm(f"Remove {info['path']} for {', '.join(info['agents'])}?", default=False)


@app.command()
def uninstall(
    agent: Agent = "shared",
    scope: Scope = "project",
    project_root: Root = None,
    dry_run: Dry = False,
    json_output: Json = False,
    yes: bool = typer.Option(False, "--yes", help="Confirm removal of verified owned files only"),
):
    """Remove managed files only. Shared targets affect all aliases, use --agent shared."""
    execute(
        "uninstall",
        agent,
        scope,
        project_root,
        json_output,
        dry_run=dry_run,
        yes=yes,
        confirm=None if json_output else confirm_uninstall,
    )


@app.command()
def doctor(
    agent: Agent = None,
    scope: Scope = None,
    project_root: Root = None,
    json_output: Json = False,
    strict: bool = typer.Option(False, "--strict", help="Fail on warnings as well as errors"),
):
    """Diagnose runtime, optional dependencies, paths and file integrity. Never runs test hooks."""
    execute("doctor", agent, scope, project_root, json_output, strict=strict)


@app.command("list")
def list_skills(
    agent: Agent = None, scope: Scope = None, project_root: Root = None, json_output: Json = False
):
    """List project and user targets once per physical directory."""
    execute("list", agent, scope, project_root, json_output)

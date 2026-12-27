from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import typer

from drun.commands.run_outputs import (
    RunOutputPlan,
    RunPlanContext,
    build_agent_error_json_text,
    build_agent_run_json_text,
    build_artifacts_text,
    build_run_output_plan as _build_run_output_plan,
    build_run_plan_text,
    build_run_summary_text as _build_run_summary_text,
    format_failed_cases_block as _format_failed_cases_block,
    log_run_summary_outputs,
    save_code_snippets as _save_code_snippets,
    write_report_artifacts,
    write_snippet_artifacts,
)
from drun.loader.collector import (
    AmbiguousTestTargetError,
    InvalidTestPathError,
    discover,
    find_project_root,
    match_tags,
    resolve_invoke_path,
)
from drun.loader.env import load_environment
from drun.loader.hooks import get_functions_for
from drun.loader.yaml_loader import (
    expand_parameters,
    format_variables_multiline,
    load_yaml_file,
)
from drun.models.case import Case
from drun.models.report import RunReport
from drun.runner.runner import Runner
from drun.utils.config import get_system_name
from drun.utils.errors import LoadError
from drun.utils.logging import get_logger, setup_logging


def _iter_unique_env_items(env: Dict[str, Any]) -> Iterator[Tuple[str, Any]]:
    seen: set[str] = set()
    for key, value in env.items():
        lowered = key.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        yield key, value


def _parse_kv(items: List[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for it in items:
        if "=" not in it:
            continue
        k, v = it.split("=", 1)
        out[k] = v
    return out


def _parse_run_target_with_case_selector(path: str) -> Tuple[str, List[str] | None]:
    run_target = (path or "").strip()
    if not run_target:
        raise ValueError("Run path cannot be empty.")

    if ":" not in run_target:
        return run_target, None

    target_path, selector_raw = run_target.rsplit(":", 1)
    target_path = target_path.strip()
    selector_raw = selector_raw.strip()
    if not target_path:
        raise ValueError("Invalid run target: missing file path before ':'.")
    if not selector_raw:
        raise ValueError(
            "Invalid case selector: provide at least one case name after ':'."
        )

    selected_case_names: List[str] = []
    seen_names: set[str] = set()
    for raw_name in selector_raw.split(","):
        case_name = raw_name.strip()
        if not case_name:
            raise ValueError(
                "Invalid case selector: case names must be non-empty and comma-separated."
            )
        if case_name in seen_names:
            continue
        seen_names.add(case_name)
        selected_case_names.append(case_name)

    if not selected_case_names:
        raise ValueError(
            "Invalid case selector: provide at least one non-empty case name."
        )
    return target_path, selected_case_names


def _write_file_log_only(logger, level: int, message: str) -> None:
    """Write a message to file log handlers without duplicating console output."""
    root_logger = logging.getLogger()
    record = logger.makeRecord(
        logger.name,
        level,
        fn="",
        lno=0,
        msg=message,
        args=(),
        exc_info=None,
    )
    for handler in root_logger.handlers:
        if isinstance(handler, logging.FileHandler):
            handler.handle(record)


def _resolve_runtime_env_file(
    env: Optional[str], env_file: Optional[str], *, json_output: bool = False
) -> Optional[Path]:
    cwd = Path.cwd()

    explicit_env_file: Optional[Path] = None
    if env_file:
        explicit_env_file = Path(env_file).expanduser()
        if not explicit_env_file.is_absolute():
            explicit_env_file = cwd / explicit_env_file
        explicit_env_file = explicit_env_file.resolve()
        if not explicit_env_file.exists():
            message = f"Environment file not found: {explicit_env_file}"
            if json_output:
                typer.echo(
                    build_agent_error_json_text(
                        command="run",
                        error_type="environment_error",
                        message=message,
                        hint="Check if -env-file path is correct",
                    )
                )
            else:
                typer.echo(f"[ERROR] {message}")
                typer.echo()
                typer.echo("Hint: Check if -env-file path is correct")
            raise typer.Exit(code=2)

    named_env_file: Optional[Path] = None
    if env:
        candidate = cwd / f".env.{env}"
        if candidate.exists():
            named_env_file = candidate.resolve()

    default_env_file = (cwd / ".env").resolve() if (cwd / ".env").exists() else None

    if explicit_env_file is not None:
        return explicit_env_file
    if named_env_file is not None:
        return named_env_file
    if default_env_file is not None:
        return default_env_file
    return None


def _run_git_lines(args: List[str]) -> List[str]:
    try:
        result = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            check=False,
            capture_output=True,
            text=True,
            cwd=Path.cwd(),
        )
    except OSError as exc:
        raise LoadError("Cannot run Git") from exc
    if result.returncode != 0:
        raise LoadError("Git query failed")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _git_repo_root() -> Path | None:
    lines = _run_git_lines(["rev-parse", "--show-toplevel"])
    if not lines:
        return None
    return Path(lines[0]).resolve()


def _is_yaml_path(path: Path) -> bool:
    return path.suffix.lower() in {".yaml", ".yml"}


def _git_changed_yaml_files() -> set[Path]:
    repo_root = _git_repo_root()
    if repo_root is None:
        return set()

    names: set[str] = set()
    commands = [
        ["diff", "--name-only", "--no-renames", "HEAD", "--"],
        ["diff", "--name-only", "--cached", "--no-renames", "HEAD", "--"],
        ["ls-files", "--others", "--exclude-standard", "--"],
    ]
    for args in commands:
        names.update(_run_git_lines(args))

    return {
        (repo_root / name).resolve()
        for name in names
        if _is_yaml_path(Path(name))
        or Path(name).suffix.lower() in (".csv", ".json")
        or Path(name).name == "dhook.py"
    }


def _discover_changed_candidate_files(path: str) -> List[Path]:
    target = Path(path)
    if target.is_file():
        return [target] if _is_yaml_path(target) else []
    if target.is_dir():
        files = sorted(target.rglob("*.yaml")) + sorted(target.rglob("*.yml"))
        from drun.api.binding import exclude_assets

        return sorted({file for file in exclude_assets(files, target) if file.is_file()})
    try:
        return discover([path])
    except (InvalidTestPathError, AmbiguousTestTargetError):
        return []


def _select_changed_run_files(path: str, *, recursive=False, reasons=None) -> list[Path]:
    from drun.planning.dependency import impact
    candidates = _discover_changed_candidate_files(path)
    changed = _git_changed_yaml_files()
    selected = []
    for file in candidates:
        from drun.planning.impact import asset_change

        reason = impact(file.resolve(), changed, recursive) or asset_change(
            file.resolve(), changed, recursive
        )
        if reason:
            selected.append(file)
            if reasons is not None:
                reasons[str(file)] = reason
    return selected


def run_cases(
    path: str,
    k: Optional[str],
    vars: List[str],
    failfast: bool,
    report: Optional[str],
    html: Optional[str],
    allure_results: Optional[str],
    log_level: str,
    env: Optional[str],
    env_file: Optional[str],
    persist_env: Optional[str],
    log_file: Optional[str],
    httpx_logs: bool,
    reveal_secrets: bool,
    response_headers: bool,
    notify: Optional[str],
    notify_only: Optional[str],
    notify_attach_html: bool,
    no_snippet: bool,
    snippet_output: Optional[str],
    snippet_lang: str,
    dry_run: bool = False,
    dry_run_limit: int = 20,
    json_output: bool = False,
    quiet: bool = False,
    json_all: bool = False,
    max_response_size: int | None = None,
    changed: bool = False,
    recursive: bool = False,
    impacted: bool = False,
    base_ref: str | None = None,
    record: bool = False,
    resume: str | None = None,
    rerun: str | None = None,
    instance: str | None = None,
    workers: int = 1,
    rate: float = 0,
    progress: bool = False,
    actor_rate: float = 0.0,
    no_retry: bool = False,
    summary_only: bool = False,
) -> None:
    if instance is not None and not (resume or rerun):
        message = "--instance requires --resume or --rerun"
        typer.echo(build_agent_error_json_text(command="run", error_type="argument_error", message=message)
                   if json_output else message)
        raise typer.Exit(2)
    if persist_env and (record or resume or rerun):
        message = "Recorded runs keep extracts in memory. Remove -persist-env."
        typer.echo(build_agent_error_json_text(command="run", error_type="argument_error", message=message)
                   if json_output else message)
        raise typer.Exit(2)
    if (resume and rerun) or (dry_run and (resume or rerun)):
        message = "Preview the original target separately. Pick one of --resume and --rerun."
        typer.echo(build_agent_error_json_text(command="run", error_type="argument_error", message=message)
                   if json_output else message)
        raise typer.Exit(2)
    input_path = path
    try:
        path, selected_case_names = _parse_run_target_with_case_selector(path)
    except ValueError as exc:
        if json_output:
            typer.echo(
                build_agent_error_json_text(
                    command="run",
                    error_type="argument_error",
                    message=str(exc),
                )
            )
        else:
            typer.echo(f"[ERROR] {exc}")
        raise typer.Exit(code=2)

    runtime_env_file = _resolve_runtime_env_file(
        env, env_file, json_output=json_output
    )
    if env is None and runtime_env_file is None and not dry_run:
        message = "Environment not found. Use -env, -env-file, or provide .env in current directory."
        hint = "\n".join(
            [
                "Usage:",
                "  drun r <path> -env <env_name>",
                "  drun r <path> -env-file /path/to/.env",
                "  drun r <path>   # auto-loads .env when present",
                "Environment file naming:",
                "  .env.dev    -> -env dev",
                "  .env.uat    -> -env uat",
                "  .env.prod   -> -env prod",
                "  .env        -> default (single-file mode)",
            ]
        )
        if json_output:
            typer.echo(
                build_agent_error_json_text(
                    command="run",
                    error_type="environment_error",
                    message=message,
                    hint=hint,
                )
            )
        else:
            typer.echo(f"[ERROR] {message}")
            typer.echo()
            typer.echo("Usage:")
            typer.echo("  drun r <path> -env <env_name>")
            typer.echo("  drun r <path> -env-file /path/to/.env")
            typer.echo("  drun r <path>   # auto-loads .env when present")
            typer.echo()
            typer.echo("Environment file naming:")
            typer.echo("  .env.dev    -> -env dev")
            typer.echo("  .env.uat    -> -env uat")
            typer.echo("  .env.prod   -> -env prod")
            typer.echo("  .env        -> default (single-file mode)")
            typer.echo()
            typer.echo("Examples:")
            typer.echo("  drun r demo -env dev")
            typer.echo("  drun r demo -env-file ./demo.env")
            typer.echo("  drun r tc_smoke.yaml")
            typer.echo("  drun r tcases -env uat")
            typer.echo("  drun r tsuites -env prod")
        raise typer.Exit(code=2)

    from uuid import uuid4
    ts = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:12]
    runtime_log_level = "CRITICAL" if (quiet or json_output or not reveal_secrets) else log_level
    setup_logging(runtime_log_level, log_file=None)
    log = get_logger("drun.commands.run")
    import logging as _logging

    _httpx_logger = _logging.getLogger("httpx")
    _httpx_logger.setLevel(_logging.INFO if httpx_logs else _logging.WARNING)

    env_label = env or "default"
    env_file_label = (
        str(runtime_env_file) if runtime_env_file is not None else "(OS env only)"
    )
    env_store = load_environment(
        env, str(runtime_env_file) if runtime_env_file is not None else None
    )
    cli_vars = _parse_kv(vars)
    global_vars: Dict[str, str] = {}
    for k2, v2 in cli_vars.items():
        global_vars[k2] = v2
        global_vars[k2.lower()] = v2

    reasons = {}
    contract_changes = None
    if impacted or base_ref:
        from drun.planning.impact import select

        try:
            if not impacted or changed or recursive or resume or rerun:
                raise LoadError("Use --impacted with optional --base-ref separately from changed or replay")
            files, contract_changes = select(path, base_ref or "HEAD", reasons, dry_run)
            if not files:
                raise LoadError("No impacted cases in selected scope")
        except (LoadError, ValueError) as exc:
            typer.echo(
                build_agent_error_json_text(command="run", error_type="impact_error", message=str(exc))
                if json_output
                else str(exc)
            )
            raise typer.Exit(2)
    elif changed or recursive:
        changed = True
        try:
            files = _select_changed_run_files(path, recursive=recursive, reasons=reasons)
        except LoadError as exc:
            typer.echo(build_agent_error_json_text(command="run", error_type="dependency_error", message=str(exc))
                       if json_output else str(exc))
            raise typer.Exit(2)
    else:
        try:
            files = discover([path])
        except (InvalidTestPathError, AmbiguousTestTargetError) as exc:
            if json_output:
                typer.echo(
                    build_agent_error_json_text(
                        command="run",
                        error_type="target_error",
                        message=str(exc),
                    )
                )
            else:
                typer.echo(str(exc))
            raise typer.Exit(code=2)
    if not files:
        pth = Path(path)
        hints: list[str] = []
        if not pth.exists():
            hints.append(
                "Path does not exist. Create it or use an existing directory/file."
            )
            if not pth.suffix:
                for ext in (".yaml", ".yml"):
                    cand = pth.with_suffix(ext)
                    if cand.exists():
                        hints.append(f"Did you mean: drun r {cand}")
                        break
        else:
            if pth.is_file():
                if pth.suffix.lower() not in {".yaml", ".yml"}:
                    hints.append("Only .yaml/.yml files are recognized.")
                    for ext in (".yaml", ".yml"):
                        cand = pth.with_suffix(ext)
                        if cand.exists():
                            hints.append(f"Try: drun r {cand}")
                            break
            elif pth.is_dir():
                hints.append(
                    "Provide a YAML file or a directory containing YAML tests under tcases/ or tsuites/."
                )
        hints.append("  drun r tcases")
        hints.append("  drun r tc_demo")
        hints.append("  drun r tcases/tc_hello.yaml")
        hints.append("  drun r ts_smoke")
        message = (
            f"No changed YAML test files found at: {path}"
            if changed
            else f"No YAML test files found at: {path}"
        )
        if changed:
            hints.insert(
                0,
                "Commit or modify a .yaml/.yml test file, or run without --changed.",
            )
        if json_output:
            typer.echo(
                build_agent_error_json_text(
                    command="run",
                    error_type="changed_error" if changed else "target_error",
                    message=message,
                    hint="\n".join(hints),
                )
            )
        else:
            typer.echo(message)
            for h in hints:
                typer.echo(h)
        raise typer.Exit(code=2)

    system_name = get_system_name()
    output_plan = _build_run_output_plan(
        path,
        files,
        ts=ts,
        system_name=system_name,
        log_file=log_file,
        html=html,
        snippet_output=snippet_output,
        no_snippet=no_snippet or not reveal_secrets,
    )
    default_log = output_plan.log_path

    if dry_run:
        setup_logging(runtime_log_level, log_file=None)
    else:
        setup_logging(runtime_log_level, log_file=default_log)
    log = get_logger("drun.commands.run")
    _httpx_logger = _logging.getLogger("httpx")
    _httpx_logger.setLevel(_logging.INFO if httpx_logs else _logging.WARNING)
    log.info("[ENV] Using environment: %s -> %s", env_label, env_file_label)

    if output_plan.temporary_single_file:
        log.info("[OUTPUT] Temporary single-file mode enabled")
    elif output_plan.scaffold_root is not None:
        log.info("[OUTPUT] Project mode enabled (root=%s)", output_plan.scaffold_root)
    else:
        log.info("[OUTPUT] Standard mode enabled")
    log.info("[OUTPUT] Log file: %s", default_log)
    if output_plan.html_path:
        log.info("[OUTPUT] HTML report: %s", output_plan.html_path)
    else:
        log.info("[OUTPUT] HTML report: disabled by default")
    if output_plan.generate_snippets and output_plan.snippet_output:
        log.info("[OUTPUT] Snippets: %s", output_plan.snippet_output)
    else:
        log.info("[OUTPUT] Snippets: disabled by default")

    base_url_candidate = (
        global_vars.get("BASE_URL")
        or global_vars.get("base_url")
        or env_store.get("BASE_URL")
        or env_store.get("base_url")
    )
    log.info("[FILTER] expression: %r", k)
    if selected_case_names:
        log.info(
            "[FILTER] case names (path selector): %s",
            ", ".join(selected_case_names),
        )

    items: List[tuple[Case, Dict[str, str]]] = []
    debug_info: List[str] = []
    selected_name_set = set(selected_case_names or [])
    selected_hits: Dict[str, int] = {name: 0 for name in selected_case_names or []}
    available_case_names: List[str] = []
    loaded_case_count = 0
    candidate_case_count = 0
    for f in files:
        try:
            loaded, meta = load_yaml_file(f)
        except LoadError as exc:
            diag = getattr(exc, "diagnostic", None)
            if json_output:
                if diag is not None:
                    typer.echo(
                        build_agent_error_json_text(
                            command="run",
                            error_type="yaml_diagnostic",
                            code=diag.code,
                            message=diag.message,
                            file=diag.file,
                            line=diag.line,
                            path=diag.path,
                            hint=diag.hint,
                            source_line=diag.source_line,
                        )
                    )
                else:
                    typer.echo(
                        build_agent_error_json_text(
                            command="run",
                            error_type="load_error",
                            message=str(exc),
                        )
                    )
                raise typer.Exit(code=2)
            if diag is not None:
                typer.echo(diag.format())
                _write_file_log_only(log, logging.ERROR, diag.format())
            else:
                log.error(str(exc))
            raise typer.Exit(code=2)
        if str(f) in reasons:
            meta = dict(meta, selection=reasons[str(f)])
        debug_info.append(f"file={f} cases={len(loaded)}")
        loaded_case_count += len(loaded)
        for c in loaded:
            case_name = c.config.name or "Unnamed Case"
            available_case_names.append(case_name)
            if selected_case_names:
                if case_name not in selected_name_set:
                    continue
                selected_hits[case_name] = selected_hits.get(case_name, 0) + 1

            candidate_case_count += 1
            tags = c.config.tags or []
            m = match_tags(tags, k)
            debug_info.append(f"  case={case_name!r} tags={tags} match={m}")
            if m:
                items.append((c, meta))

    if selected_case_names:
        missing_case_names = [
            name for name in selected_case_names if selected_hits.get(name, 0) <= 0
        ]
        if missing_case_names:
            requested_display = ", ".join(selected_case_names)
            available_display = (
                ", ".join(available_case_names) if available_case_names else "(none)"
            )
            error_message = (
                "No matched case names for run target "
                f"'{path}': requested=[{requested_display}] available=[{available_display}]"
            )
            log.error("[FILTER] %s", error_message)
            typer.echo(build_agent_error_json_text(command="run", error_type="selection_error", message=error_message) if json_output else f"[ERROR] {error_message}")
            raise typer.Exit(code=2)

        duplicate_names = [name for name, count in selected_hits.items() if count > 1]
        if duplicate_names:
            log.warning(
                "[FILTER] Duplicate case names matched and all will run: %s",
                ", ".join(duplicate_names),
            )

    if not items:
        if json_output:
            typer.echo(build_agent_error_json_text(command="run", error_type="selection_error", message="No Cases matched tag expression."))
            raise typer.Exit(2)
        typer.echo("[ERROR] No Cases matched tag expression.")
        typer.echo("Scanned:")
        typer.echo(f"  Files: {len(files)}")
        typer.echo(f"  Cases: {loaded_case_count}")
        if selected_case_names:
            typer.echo(f"  Cases after selector: {candidate_case_count}")
        typer.echo("Fix:")
        typer.echo(f"  drun t {path}")
        if k:
            typer.echo(f"  drun r {path}")
        else:
            typer.echo("  Add at least one Case with matching tags or steps")
        if log.isEnabledFor(logging.DEBUG):
            typer.echo("Debug:")
            for line in debug_info:
                typer.echo(f"  {line}")
        raise typer.Exit(code=2)

    parameterized_items: List[tuple[Case, Dict[str, str], List[Dict[str, Any]]]] = []
    try:
        for c, meta in items:
            param_sets = expand_parameters(c.parameters, source_path=meta.get("file"))
            parameterized_items.append((c, meta, param_sets))
        from drun.planning.planner import ExecutionPlan
        plan = ExecutionPlan(parameterized_items, base_url_candidate, global_vars, env_store,
                             environment_id=f"{env_label}:{env_file_label}")
        plan.validate(preview=dry_run)
        if no_retry:
            for case, _, _ in plan.groups:
                for step in case.steps:
                    if step.retry is not None:
                        step.retry = 0
    except LoadError as exc:
        log.error(str(exc))
        typer.echo(build_agent_error_json_text(command="run", error_type="validation_error", message=str(exc)) if json_output else f"[ERROR] {exc}")
        raise typer.Exit(code=2)

    if dry_run:
        from drun.commands.dry_run import (
            build_dry_run_agent_json_text,
            build_dry_run_plan_text,
        )

        dry_run_kwargs = dict(
            target=path,
            env_label=env_label,
            env_file_label=env_file_label,
            base_url=base_url_candidate,
            files_count=len(files),
            items=items,
            parameterized_items=parameterized_items,
            tag_filter=k,
            case_selector=selected_case_names,
            global_vars=global_vars,
            env_store=env_store,
            dry_run_limit=dry_run_limit,
        )
        if json_output:
            typer.echo(build_dry_run_agent_json_text(**dry_run_kwargs, reveal_secrets=reveal_secrets))
        else:
            typer.echo(
                build_dry_run_plan_text(
                    **dry_run_kwargs,
                    reveal_secrets=reveal_secrets,
                )
            )
        raise typer.Exit(code=0)

    case_instance_count = plan.count
    run_plan_context = RunPlanContext(
        target=path,
        environment=env_label,
        env_file=env_file_label,
        base_url=base_url_candidate,
        files_count=len(files),
        cases_count=len(items),
        case_instances_count=case_instance_count,
        tag_filter=k,
        case_selector=selected_case_names,
        failfast=failfast,
        selection=reasons,
        cli_vars_keys=cli_vars.keys(),
        output_plan=output_plan,
        json_report=report,
        allure_results=allure_results,
        log_level=log_level,
        reveal_secrets=reveal_secrets,
        response_headers=response_headers,
        httpx_logs=httpx_logs,
        snippet_lang=snippet_lang,
    )
    if not quiet and not (rerun or resume):
        log.info(build_run_plan_text(run_plan_context))

    persist_file = (
        persist_env
        or env_file
        or (str(runtime_env_file) if runtime_env_file is not None else ".env")
    )

    runner = Runner(
        log=log,
        failfast=failfast,
        log_debug=(log_level.upper() == "DEBUG"),
        reveal_secrets=reveal_secrets,
        log_response_headers=response_headers,
        persist_env_file=persist_file,
        actors=plan.actors,
        max_response_size=max_response_size,
    )
    runner.no_retry = no_retry
    from drun.tasks.execution import execute
    try:
        instance_results, journal = execute(
            plan, runner, failfast=failfast, path=path, hooks=get_functions_for, record=record,
            resume=resume, rerun=rerun, instance=instance, workers=workers, rate=rate, actor_rate=actor_rate, progress=progress)
    except LoadError as exc:
        typer.echo(build_agent_error_json_text(command="run", error_type="configuration_error",
                                               message=str(exc)) if json_output else str(exc))
        raise typer.Exit(2)
    if journal:
        from dataclasses import replace
        case_instance_count = len(journal.rows)
        run_plan_context = replace(run_plan_context, case_instances_count=case_instance_count)
    report_obj: RunReport = runner.build_report(instance_results)
    if not reveal_secrets:
        from drun.utils.mask import mask_body
        report_obj = RunReport.model_validate(mask_body(report_obj.model_dump()))
    s = report_obj.summary
    from drun.api.binding import catalogs

    active = catalogs.get() or {}
    if len(active) == 1:
        from drun.coverage.evidence import record

        cat = next(iter(active.values()))
        try:
            s["coverage"] = record(cat, plan, instance_results, journal, contract_changes)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            s["coverage_error"] = type(exc).__name__
    if journal:
        s.update(run_id=journal.run_id, plan_id=journal.plan_id, parent_run_id=journal.parent,
                 handoff=f"drun history {journal.run_id} --handoff")
    from collections import Counter
    s["failure_categories"] = dict(Counter(
        st.category or "execution_error" for c in instance_results for st in c.steps if st.status == "failed"
    ))
    s["all_steps_skipped"] = sum(bool(c.steps) and all(st.status == "skipped" for st in c.steps) for c in instance_results)
    s["recovered"] = sum(1 for c in instance_results for step in c.steps
                         if step.status == "passed" and (step.attempt or 0) > 1)
    s.update(planned=case_instance_count, not_started=case_instance_count - len(instance_results))
    log.info(
        "[CASE] Total: %s Passed: %s Failed: %s Skipped: %s",
        s["total"],
        s.get("passed", 0),
        s.get("failed", 0),
        s.get("skipped", 0),
    )
    if "steps_total" in s:
        log.info(
            "[STEP] Total: %s Passed: %s Failed: %s Skipped: %s",
            s.get("steps_total", 0),
            s.get("steps_passed", 0),
            s.get("steps_failed", 0),
            s.get("steps_skipped", 0),
        )

    html_target = output_plan.html_path

    write_report_artifacts(
        report_obj,
        json_path=report,
        html_path=html_target,
        allure_results=allure_results,
        environment=env,
        log=log,
    )

    from drun.commands.delivery import deliver
    from drun.utils.config import config_defaults
    with config_defaults(env_store):
        delivery = deliver(report_obj, notify=notify, notify_only=notify_only,
                           notify_attach_html=notify_attach_html, html_target=html_target,
                           default_log=default_log, log=log)
    if delivery and report:
        from drun.reporter.json_reporter import write_json
        write_json(report_obj, report)

    write_snippet_artifacts(
        output_plan,
        items,
        snippet_lang,
        env_store,
        log,
        snippet_writer=_save_code_snippets,
    )
    if not json_output:
        artifacts_text = build_artifacts_text(
            output_plan=output_plan,
            json_report=report,
            allure_results=allure_results,
            snippet_lang=snippet_lang,
        )
        log_run_summary_outputs(
            report_obj,
            log=log,
            run_target=path,
            env=env,
            env_file=env_file,
            artifacts_text=artifacts_text,
        )
    else:
        typer.echo(
            build_agent_run_json_text(
                report=report_obj,
                context=run_plan_context,
                include_all_cases=json_all, summary_only=summary_only,
            )
        )

    if s.get("failed", 0) > 0:
        raise typer.Exit(code=1)

"""Dry-run plan preview for `drun r -dry-run`.

Renders a side-effect-free preview of test execution plan:
which cases match, how parameters expand, what steps will run.
No HTTP requests, no hooks, no report/output artifacts.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from drun.api.binding import preview_path
from drun.planning.planner import preview_variables, static_render as _safe_render
from drun.utils.mask import mask_body
from drun.models.case import Case
from drun.models.step import Step


def _step_values(step, case_values, overrides, env):
    actor = env.get("actors", {}).get(step.actor, {}) if step.actor else {}
    base = {**case_values, **actor.get("variables", {}), **overrides}
    return {**base, **_safe_render(step.variables, base, env), **overrides}



def _json_truncate(obj: Any, max_chars: int = 200) -> str:
    """JSON-dump an object, truncate if too long."""
    try:
        text = json.dumps(obj, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        text = str(obj)
    if len(text) <= max_chars:
        return text
    keys_hint = ""
    if isinstance(obj, dict):
        keys_hint = f", {len(obj)} keys"
    elif isinstance(obj, list):
        keys_hint = f", {len(obj)} items"
    truncated = text[:max_chars].rstrip()
    return f"{truncated}\n... (truncated{keys_hint}, {len(text)} chars)"


def _format_params(params: Dict[str, Any]) -> str:
    """Format parameter dict as 'key=value, key=value'."""
    if not params:
        return "(none)"
    return ", ".join(f"{k}={v!r}" for k, v in params.items())


def _preview_step(step: Step, global_vars: Dict[str, Any], env_store: Dict[str, Any], reveal: bool = True) -> str:
    """Render a single step as a human-readable line."""
    indent = "    "
    lines: List[str] = []

    # Merge step-local variables over global
    step_vars: Dict[str, Any] = {**global_vars}


    # --- Request step ---
    if step.request is not None:
        method = (step.request.method or "GET").upper()
        path_raw = step.request.path or "/"
        path_rendered = preview_path(step, step_vars, env_store)
        if not reveal:
            path_rendered = mask_body(path_rendered)

        if step.actor:
            lines.append(f"{indent}actor: {step.actor}")
        if step.poll:
            lines.append(f"{indent}poll: {step.poll.interval} / {step.poll.timeout}")
        # Build the step header
        retry_suffix = ""
        if step.retry is not None:
            from drun.models.retry import get_retry_max, get_retry_every
            rm = get_retry_max(step.retry)
            re = get_retry_every(step.retry)
            if rm > 1:
                parts = [f"retry={rm}"]
                if re != "0s":
                    parts.append(f"every={re}")
                retry_suffix = " (" + " ".join(parts) + ")"
        lines.append(f"{indent}request  {method} {path_rendered}{retry_suffix}")

        # Headers
        if step.request.headers:
            header_lines: List[str] = []
            for hk, hv in step.request.headers.items():
                rendered = _safe_render(hv, step_vars, env_store)
                if not reveal:
                    rendered = mask_body({hk: rendered})[hk]
                header_lines.append(f"{hk}: {rendered}")
            if header_lines:
                lines.append(f"{indent}  headers: {', '.join(header_lines)}")

        # Body (truncated)
        body = getattr(step.request, "body", None)
        if body is not None:
            body_rendered = _safe_render(body, step_vars, env_store)
            body_text = _json_truncate(body_rendered if reveal else mask_body(body_rendered), max_chars=200)
            lines.append(f"{indent}  body: {body_text}")

        # Checks
        if step.checks:
            check_parts: List[str] = []
            for chk in step.checks:
                expect = chk.expect if reveal else mask_body({"check": chk.check, "expect": chk.expect})["expect"]
                check_parts.append(f"{chk.comparator}({chk.check}, {expect!r})")
            lines.append(f"{indent}  checks: {', '.join(check_parts)}")

        # Extracts
        if step.extract:
            extract_parts: List[str] = []
            for var_name, expr in step.extract.items():
                extract_parts.append(f"{var_name} <= {expr}")
            lines.append(f"{indent}  extracts: {', '.join(extract_parts)}")

        # Unresolved tokens
        unresolved = _collect_unresolved(
            path_raw, step.request.headers, body, step_vars, env_store
        )
        if unresolved:
            lines.append(f"{indent}  <dynamic: {', '.join(sorted(unresolved))}>")

        # Skip marker
        if step.skip:
            skip_val = _safe_render(step.skip, step_vars, env_store) if isinstance(step.skip, str) else str(step.skip)
            lines.append(f"{indent}  skip: {skip_val}")

    # --- Invoke step ---
    elif step.invoke is not None:
        invoke_target = step.invoke
        selectors: List[str] = []
        if step.invoke_case_name:
            selectors.append(f"case={step.invoke_case_name}")
        if step.invoke_case_names:
            selectors.append(f"cases={','.join(step.invoke_case_names)}")
        selector_str = f" ({', '.join(selectors)})" if selectors else ""

        lines.append(f"{indent}invoke   {invoke_target}{selector_str}")

    # --- Sleep step ---
    elif step.sleep is not None:
        sleep_val = step.sleep
        sleep_rendered = _safe_render(str(sleep_val), step_vars, env_store)
        lines.append(f"{indent}sleep    {sleep_rendered}ms")

    return "\n".join(lines)


def _collect_unresolved(
    path_raw: str,
    headers: Dict[str, str] | None,
    body: Any,
    variables: Dict[str, Any],
    envmap: Dict[str, Any] | None,
) -> set[str]:
    """Collect template tokens that remain unresolved after static render."""
    import re as _re

    unresolved: set[str] = set()
    from drun.planning.planner import static_render

    texts_to_check: List[str] = [path_raw]

    if headers:
        for hv in headers.values():
            texts_to_check.append(str(hv))

    if isinstance(body, str):
        texts_to_check.append(body)
    elif isinstance(body, dict):
        for v in body.values():
            if isinstance(v, str):
                texts_to_check.append(v)

    for text in texts_to_check:
        if not isinstance(text, str):
            continue
        tokens = _re.findall(r"\$\{([^{}]+)\}", text)
        for token in tokens:
            original = "${" + token + "}"
            if static_render(original, variables, envmap) == original:
                unresolved.add(token.split("(")[0])

    return unresolved


def _preview_step_json(
    step: Step,
    global_vars: Dict[str, Any],
    env_store: Dict[str, Any],
    *,
    source_file: str | None,
) -> Dict[str, Any]:
    step_vars: Dict[str, Any] = {**global_vars}


    payload: Dict[str, Any] = {
        "step_id": step.id, "actor": step.actor, "depends_on": step.depends_on,
        "name": step.name,
        "source_file": step.source_file or source_file,
        "source_line": step.source_line,
    }

    if step.request is not None:
        method = (step.request.method or "GET").upper()
        path_raw = step.request.path or "/"
        request: Dict[str, Any] = {
            "method": method,
            "path": preview_path(step, step_vars, env_store),
        }
        if step.binding:
            payload["api_id"] = step.binding.op.id
            payload["contract_policy"] = {
                k: v for k, v in step.binding.policy.items() if k in ("request", "response", "poll_scope")
            }
        if step.actor:
            request["base_url"] = env_store.get("actors", {}).get(step.actor, {}).get("base_url")
        for key in ("params", "data", "files", "stream_protocol", "stream_limit", "stream_timeout", "stream_deadline"):
            value = getattr(step.request, key)
            if value is not None:
                request[key] = _safe_render(value, step_vars, env_store)
        dynamic = _collect_unresolved(path_raw, step.request.headers, step.request.body, step_vars, env_store)
        if dynamic:
            payload["runtime_only"] = sorted(dynamic)
        if step.poll:
            payload["poll"] = step.poll.model_dump()
        if step.request.headers:
            request["headers"] = {
                hk: _safe_render(hv, step_vars, env_store)
                for hk, hv in step.request.headers.items()
            }
        body = getattr(step.request, "body", None)
        if body is not None:
            request["body"] = _safe_render(body, step_vars, env_store)
        if step.binding:
            from drun.contracts.validation import inspect_request

            payload["contract_preview"] = inspect_request(step, request, preview=True)
        if step.retry is not None:
            from drun.models.retry import get_retry_every, get_retry_max

            request["retry"] = {
                "max": get_retry_max(step.retry),
                "every": get_retry_every(step.retry),
            }
        payload.update(
            {
                "type": "request",
                "request": request,
                "checks": [
                    {
                        "assertion_id": chk.id,
                        "check": chk.check,
                        "comparator": chk.comparator,
                        "expect": _safe_render(chk.expect, step_vars, env_store),
                    }
                    for chk in step.checks
                ],
                "extracts": dict(step.extract or {}),
            }
        )
    elif step.invoke is not None:
        payload.update(
            {
                "type": "invoke",
                "invoke": step.invoke,
                "invoke_case_name": step.invoke_case_name,
                "invoke_case_names": list(step.invoke_case_names or []),
            }
        )
    elif step.sleep is not None:
        payload.update(
            {
                "type": "sleep",
                "sleep_ms": _safe_render(str(step.sleep), step_vars, env_store),
            }
        )
    else:
        payload["type"] = "unknown"

    if step.poll:
        payload["poll"] = step.poll.model_dump()
    if step.skip:
        payload["skip"] = _safe_render(step.skip, step_vars, env_store) if isinstance(step.skip, str) else step.skip
    return payload


def build_dry_run_agent_envelope(
    *,
    target: str,
    env_label: str,
    env_file_label: str,
    base_url: str | None,
    files_count: int,
    items: list[tuple[Case, Dict[str, str]]],
    parameterized_items: list[tuple[Case, Dict[str, str], List[Dict[str, Any]]]],
    tag_filter: str | None,
    case_selector: list[str] | None,
    global_vars: Dict[str, Any],
    env_store: Dict[str, Any],
    dry_run_limit: int,
    reveal_secrets: bool = True,
) -> Dict[str, Any]:
    case_instance_count = sum(len(ps) for _, _, ps in parameterized_items)
    cases: List[Dict[str, Any]] = []

    for case, meta, param_sets in parameterized_items:
        source_file = meta.get("file", "unknown")
        case_obj: Dict[str, Any] = {
            "selection": meta.get("selection", "target"),
            "case_id": case.config.id,
            "name": case.config.name or "Unnamed",
            "source_file": source_file,
            "tags": list(case.config.tags or []),
            "instances_total": len(param_sets),
            "instances_shown": min(len(param_sets), dry_run_limit),
            "instances": [],
        }
        for idx, param_set in enumerate(param_sets[:dry_run_limit], start=1):
            step_vars = preview_variables(case, param_set, global_vars, env_store)
            case_obj["instances"].append(
                {
                    "index": idx,
                    "instance_id": f"{case.config.id or str(source_file) + ':' + str(case.config.name)}#{idx}",
                    "base_url": _safe_render(case.config.base_url or base_url, step_vars, env_store),
                    "parameters": dict(param_set),
                    "steps": [
                        _preview_step_json(
                            step,
                            _step_values(step, step_vars, global_vars, env_store),
                            env_store,
                            source_file=source_file,
                        )
                        for step in case.steps
                    ],
                }
            )
        cases.append(case_obj)

    envelope = {
        "schema_version": "drun.agent.v1",
        "ok": True,
        "command": "run",
        "outcome": "passed",
        "data": {
            "plan": {
                "dry_run": True,
                "target": target,
                "environment": env_label,
                "env_file": env_file_label,
                "base_url": base_url,
                "files_count": files_count,
                "cases_count": len(items),
                "case_instances_count": case_instance_count,
                "tag_filter": tag_filter,
                "case_selector": case_selector or [],
                "http_requests_sent": 0,
                "hooks_executed": False,
                "reports_written": False,
            },
            "cases": cases,
        },
        "error": None,
    }


    return envelope if reveal_secrets else mask_body(envelope)


def build_dry_run_agent_json_text(**kwargs: Any) -> str:
    return json.dumps(
        build_dry_run_agent_envelope(**kwargs),
        ensure_ascii=False,
        indent=2,
    )


def build_dry_run_plan_text(
    *,
    target: str,
    env_label: str,
    env_file_label: str,
    base_url: str | None,
    files_count: int,
    items: list[tuple[Case, Dict[str, str]]],
    parameterized_items: list[tuple[Case, Dict[str, str], List[Dict[str, Any]]]],
    tag_filter: str | None,
    case_selector: list[str] | None,
    global_vars: Dict[str, Any],
    env_store: Dict[str, Any],
    dry_run_limit: int,
    reveal_secrets: bool,
) -> str:
    """Build the dry-run plan text output."""
    lines: List[str] = []

    # Banner
    lines.append("")
    lines.append("=" * 60)
    lines.append("  DRY RUN")
    lines.append("  No HTTP requests will be sent.")
    lines.append("  Hooks, notifications, reports, snippets, and persist-env are disabled.")
    lines.append("=" * 60)
    lines.append("")

    # Plan header
    lines.append("[PLAN]")
    lines.append(f"Target: {target}")
    lines.append(f"Environment: {env_label}")
    lines.append(f"Env file: {env_file_label}")
    if not reveal_secrets:
        base_url = mask_body(base_url)
    lines.append(f"Base URL: {base_url or '(not set / unresolved)'}")
    lines.append(f"Files: {files_count}")
    lines.append(f"Cases: {len(items)}")

    case_instance_count = sum(len(ps) for _, _, ps in parameterized_items)
    lines.append(f"Case instances: {case_instance_count}")
    lines.append(f"Tag filter: {tag_filter or '(none)'}")
    cs_display = ", ".join(case_selector) if case_selector else "(none)"
    lines.append(f"Case selector: {cs_display}")
    lines.append("")

    # Per-case detail
    for idx, (case, meta, param_sets) in enumerate(parameterized_items, start=1):
        case_name = case.config.name or "Unnamed"
        source_file = meta.get("file", "unknown")
        tags = ", ".join(case.config.tags) if case.config.tags else "(none)"

        lines.append(f"[CASE #{idx}]")
        if meta.get("selection"):
            lines.append(f"Selected: {meta['selection']}")
        lines.append(f"Name: {case_name}")
        lines.append(f"Source: {source_file}")
        lines.append(f"Tags: {tags}")
        lines.append(f"Instances: {len(param_sets)}")
        lines.append("")

        display_count = min(len(param_sets), dry_run_limit)
        for i, param_set in enumerate(param_sets[:display_count]):
            lines.append(f"  Instance #{i + 1}")
            lines.append(f"  Params: {_format_params(param_set if reveal_secrets else mask_body(param_set))}")
            lines.append("")

            # Blend param values into step variables for rendering
            step_vars = preview_variables(case, param_set, global_vars, env_store)

            # Steps
            lines.append("  Steps:")
            for si, step in enumerate(case.steps, start=1):
                step_text = _preview_step(step, _step_values(step, step_vars, global_vars, env_store), env_store, reveal_secrets)
                lines.append(f"    {si}. {step_text.strip()}")
            lines.append("")

        if len(param_sets) > dry_run_limit:
            remaining = len(param_sets) - dry_run_limit
            lines.append(
                f"  ... and {remaining} more instance(s). "
                f"Use -dry-run-limit {len(param_sets)} to show all."
            )
            lines.append("")

    # Footer summary
    lines.append("[SUMMARY]")
    lines.append(f"Files: {files_count}")
    lines.append(f"Cases: {len(items)}")
    lines.append(f"Case instances: {case_instance_count}")
    lines.append(f"HTTP requests sent: 0")
    lines.append("")

    return "\n".join(lines)

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from drun.models.report import CheckResult, to_report_safe
from drun.models.checks import Check
from drun.runner.checks import compare
from drun.runner.protocols import RunnerProtocol


def evaluate_checks(
    *,
    runner: RunnerProtocol,
    check_rules: List[Check],
    variables: Dict[str, Any],
    funcs: Dict[str, Any] | None,
    envmap: Dict[str, Any] | None,
    resp_obj: Dict[str, Any],
) -> Tuple[List[CheckResult], bool]:
    check_results: List[CheckResult] = []
    step_failed = False
    for v in check_rules:
        rendered_check = runner._render(v.check, variables, funcs, envmap)
        original_check = v.check.strip() if isinstance(v.check, str) else None
        if not isinstance(rendered_check, str):
            if original_check and original_check.startswith("$") and rendered_check is None:
                check_str = original_check
                actual = runner._resolve_check(check_str, resp_obj)
            else:
                actual = rendered_check
                check_str = str(v.check)
        else:
            check_str = rendered_check
            actual = runner._resolve_check(check_str, resp_obj)
        expect_rendered = runner._render(v.expect, variables, funcs, envmap)
        passed, err = compare(v.comparator, actual, expect_rendered)
        msg = err
        if not passed and msg is None:
            addon = ""
            if isinstance(check_str, str) and check_str.startswith("body."):
                addon = " | unsupported 'body.' syntax; use '$' (e.g., $.path.to.field)"
            msg = f"Check failed: {check_str} {v.comparator} {expect_rendered!r} (actual={actual!r}){addon}"
        check_results.append(
            CheckResult(
                assertion_id=v.id or f"A{len(check_results)+1}",
                check=str(check_str),
                comparator=v.comparator,
                expect=to_report_safe(expect_rendered),
                actual=to_report_safe(actual),
                passed=bool(passed),
                message=msg,
            )
        )
        if not passed:
            step_failed = True
            if runner.log:
                expect_fmt = runner._format_log_value(expect_rendered)
                prefix = f"[CHECK] {check_str} {v.comparator} {expect_fmt} => actual="
                indent_len = len(prefix.split("\n")[-1])
                actual_fmt = runner._format_log_value(actual, prefix_len=indent_len)
                runner.log.error(prefix + actual_fmt + " | FAIL")
        else:
            if runner.log:
                expect_fmt = runner._format_log_value(expect_rendered)
                prefix = f"[CHECK] {check_str} {v.comparator} {expect_fmt} => actual="
                indent_len = len(prefix.split("\n")[-1])
                actual_fmt = runner._format_log_value(actual, prefix_len=indent_len)
                runner.log.info(prefix + actual_fmt + " | PASS")

    return check_results, step_failed

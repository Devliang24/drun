from __future__ import annotations

import re


def source_line(raw_text: str | None, line: int | None) -> str | None:
    if raw_text is None or line is None or line < 1:
        return None
    lines = raw_text.splitlines()
    if line > len(lines):
        return None
    return lines[line - 1].rstrip()


def find_top_level_key_location(raw_text: str | None, key: str) -> int | None:
    if not raw_text:
        return None
    pattern = re.compile(rf"^{re.escape(key)}\s*:")
    for idx, line in enumerate(raw_text.splitlines(), start=1):
        if pattern.match(line):
            return idx
    return None


_STEPS = re.compile(r"^( *)steps\s*:\s*(?:#.*)?$")
_ITEM = re.compile(r"^ *-(?:\s|$)")


def _step_start(lines: list[str], step_index: int) -> tuple[int, int] | None:
    """Find the direct children of steps, independent of mapping key order."""
    base = indent = None
    for idx, line in enumerate(lines):
        if base is None:
            match = _STEPS.match(line)
            if match:
                base = len(match[1])
            continue
        stripped = line.lstrip(" ")
        if not stripped or stripped.startswith("#"):
            continue
        level = len(line) - len(stripped)
        if not _ITEM.match(line):
            if level <= base:
                break
            continue
        if level < base:
            break
        if indent is None:
            indent = level
        if level == indent:
            if step_index == 0:
                return idx, level
            step_index -= 1
    return None


def find_step_field_location(
    raw_text: str,
    step_index: int,
    field: str,
) -> tuple[int, int, int, str] | None:
    """Locate the line/indentation for a field inside a step."""

    lines = raw_text.splitlines()
    start = _step_start(lines, step_index)
    if start is None:
        return None
    step_start, step_indent = start

    expected_indent = step_indent + 2
    field_prefix = f"{field}:"

    for idx in range(step_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if indent <= step_indent and _ITEM.match(line):
            break
        if not stripped:
            continue
        if stripped.startswith(field_prefix):
            if indent > expected_indent:
                return idx + 1, indent, expected_indent, line.rstrip()
            return None

    return None


def find_request_subfield_location(
    raw_text: str,
    step_index: int,
    subfield: str,
) -> tuple[int, str] | None:
    """Best-effort locate a request subfield line, e.g. `request.json`."""

    lines = raw_text.splitlines()
    start = _step_start(lines, step_index)
    if start is None:
        return None
    step_start, step_indent = start

    expected_step_child_indent = step_indent + 2
    request_indent = None
    request_start = None
    for idx in range(step_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if indent <= step_indent and _ITEM.match(line):
            break
        if not stripped:
            continue
        if stripped.startswith("request:") and indent == expected_step_child_indent:
            request_indent = indent
            request_start = idx
            break

    if request_indent is None or request_start is None:
        return None

    expected_sub_indent = request_indent + 2
    sub_prefix = f"{subfield}:"
    for idx in range(request_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if not stripped:
            continue
        if indent <= request_indent and not stripped.startswith("#"):
            break
        if stripped.startswith(sub_prefix) and indent == expected_sub_indent:
            return idx + 1, line.rstrip()

    return None


def find_step_child_location(
    raw_text: str,
    step_index: int,
    field: str,
) -> tuple[int, str] | None:
    lines = raw_text.splitlines()
    start = _step_start(lines, step_index)
    if start is None:
        return None
    step_start, step_indent = start

    expected_indent = step_indent + 2
    field_prefix = f"{field}:"
    for idx in range(step_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if indent <= step_indent and _ITEM.match(line):
            break
        if not stripped:
            continue
        if stripped.startswith(field_prefix) and indent == expected_indent:
            return idx + 1, line.rstrip()
    return None


def find_step_item_location(raw_text: str, step_index: int) -> tuple[int, str] | None:
    lines = raw_text.splitlines()
    start = _step_start(lines, step_index)
    if start is None:
        return None
    idx, _ = start
    return idx + 1, lines[idx].rstrip()


def find_step_check_item_location(
    raw_text: str,
    step_index: int,
    check_index: int,
) -> tuple[int, str] | None:
    lines = raw_text.splitlines()
    start = _step_start(lines, step_index)
    if start is None:
        return None
    step_start, step_indent = start

    check_start = None
    check_indent = None
    expected_indent = step_indent + 2
    for idx in range(step_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if indent <= step_indent and _ITEM.match(line):
            break
        if not stripped:
            continue
        if stripped.startswith("check:") and indent == expected_indent:
            check_start = idx
            check_indent = indent
            break

    if check_start is None or check_indent is None:
        return None

    current_check = -1
    expected_check_indent = None
    for idx in range(check_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if not stripped or stripped.startswith("#"):
            continue
        item = _ITEM.match(line)
        if indent < check_indent or (indent == check_indent and not item):
            break
        if item and expected_check_indent is None:
            expected_check_indent = indent
        if item and indent == expected_check_indent:
            current_check += 1
            if current_check == check_index:
                return idx + 1, line.rstrip()

    return check_start + 1, lines[check_start].rstrip()

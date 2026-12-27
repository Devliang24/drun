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


def find_step_field_location(
    raw_text: str,
    step_index: int,
    field: str,
) -> tuple[int, int, int, str] | None:
    """Locate the line/indentation for a field inside a step."""

    lines = raw_text.splitlines()
    step_pattern = re.compile(r"^\s*-\s+name\s*:")
    current_step = -1
    step_indent = None
    step_start = None

    for idx, line in enumerate(lines):
        if step_pattern.match(line):
            current_step += 1
            if current_step == step_index:
                step_indent = len(line) - len(line.lstrip(" "))
                step_start = idx
                break

    if step_start is None or step_indent is None:
        return None

    expected_indent = step_indent + 2
    field_prefix = f"{field}:"

    for idx in range(step_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if step_pattern.match(line) and indent <= step_indent:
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
    step_pattern = re.compile(r"^\s*-\s+name\s*:")
    current_step = -1
    step_indent = None
    step_start = None

    for idx, line in enumerate(lines):
        if step_pattern.match(line):
            current_step += 1
            if current_step == step_index:
                step_indent = len(line) - len(line.lstrip(" "))
                step_start = idx
                break

    if step_start is None or step_indent is None:
        return None

    expected_step_child_indent = step_indent + 2
    request_indent = None
    request_start = None
    for idx in range(step_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if step_pattern.match(line) and indent <= step_indent:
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
    step_pattern = re.compile(r"^\s*-\s+name\s*:")
    current_step = -1
    step_indent = None
    step_start = None

    for idx, line in enumerate(lines):
        if step_pattern.match(line):
            current_step += 1
            if current_step == step_index:
                step_indent = len(line) - len(line.lstrip(" "))
                step_start = idx
                break

    if step_start is None or step_indent is None:
        return None

    expected_indent = step_indent + 2
    field_prefix = f"{field}:"
    for idx in range(step_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if step_pattern.match(line) and indent <= step_indent:
            break
        if not stripped:
            continue
        if stripped.startswith(field_prefix) and indent == expected_indent:
            return idx + 1, line.rstrip()
    return None


def find_step_item_location(raw_text: str, step_index: int) -> tuple[int, str] | None:
    lines = raw_text.splitlines()
    step_pattern = re.compile(r"^\s*-\s+name\s*:")
    current_step = -1
    for idx, line in enumerate(lines):
        if step_pattern.match(line):
            current_step += 1
            if current_step == step_index:
                return idx + 1, line.rstrip()
    return None


def find_step_check_item_location(
    raw_text: str,
    step_index: int,
    check_index: int,
) -> tuple[int, str] | None:
    lines = raw_text.splitlines()
    step_pattern = re.compile(r"^\s*-\s+name\s*:")
    current_step = -1
    step_indent = None
    step_start = None

    for idx, line in enumerate(lines):
        if step_pattern.match(line):
            current_step += 1
            if current_step == step_index:
                step_indent = len(line) - len(line.lstrip(" "))
                step_start = idx
                break

    if step_start is None or step_indent is None:
        return None

    check_start = None
    check_indent = None
    expected_indent = step_indent + 2
    for idx in range(step_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if step_pattern.match(line) and indent <= step_indent:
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
    expected_check_indent = check_indent + 2
    for idx in range(check_start + 1, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if not stripped:
            continue
        if indent <= check_indent and not stripped.startswith("#"):
            break
        if stripped.startswith("-") and indent == expected_check_indent:
            current_check += 1
            if current_check == check_index:
                return idx + 1, line.rstrip()

    return check_start + 1, lines[check_start].rstrip()

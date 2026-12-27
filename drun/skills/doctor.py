"""Offline checks. Do not import project modules, source profiles or invoke other executables."""

from __future__ import annotations

import os
import re
import shutil
import sys
import sysconfig
from importlib import metadata
from pathlib import Path

import drun

from .errors import MESSAGES, SkillError
from .manifest import scan
from .targets import kind

REQUIRED = (
    "click",
    "httpx",
    "pydantic",
    "jmespath",
    "PyYAML",
    "rich",
    "typer",
    "fastapi",
    "uvicorn",
    "Faker",
)
HINTS = {
    "unmanaged": MESSAGES[12],
    "outdated": "Run drun skill update --dry-run.",
    "newer": MESSAGES[7],
    "modified": MESSAGES[4],
    "incomplete": MESSAGES[8],
    "not_installed": "Run drun skill install for the intended agent.",
}


def installed(name):
    try:
        return metadata.version(name)
    except (metadata.PackageNotFoundError, ValueError):
        return None


def writable(path):
    while kind(path) == "missing" and path.parent != path:
        path = path.parent
    return kind(path) == "dir" and os.access(path, os.W_OK | os.X_OK)


def valid_entry(target, hashes):
    file = target.path / "SKILL.md"
    if "SKILL.md" not in hashes or file.stat().st_size > 1024 * 1024:
        return False
    text = file.read_text(encoding="utf-8")
    refs = re.findall(r"references/[^\s)\x60\]]+?\.md", text)
    return bool(re.search(r"^name: drun-usage\s*$", text, re.MULTILINE)) and all(
        name in hashes for name in refs
    )


def diagnose(bundle, selected, cli_version):
    checks, rows, active = [], [], []

    def check(name, level, detail, hint="", **facts):
        checks.append(dict(name=name, level=level, detail=detail, hint=hint, **facts))

    check(
        "python",
        "ok" if sys.version_info >= (3, 10) else "error",
        sys.version.split()[0],
        executable=sys.executable,
        virtualenv=sys.prefix != sys.base_prefix,
    )
    dist = installed("drun")
    ok = dist == drun.__version__ == cli_version
    check(
        "drun",
        "ok" if ok else "warning",
        drun.__version__,
        "" if ok else "Check the active environment or editable checkout.",
        module=drun.__file__,
        cli_version=cli_version,
        metadata_version=dist,
    )
    cli = shutil.which("drun")
    matches = cli and Path(cli).parent.resolve() == Path(sysconfig.get_path("scripts")).resolve()
    if matches and os.name != "nt":
        with open(cli, "rb") as stream:
            line = stream.readline(1024).strip()
        if line.startswith(b"#!") and b"python" in line:
            matches = Path(os.fsdecode(line[2:])).parent == Path(sys.executable).parent
    check(
        "path",
        "ok" if matches else "warning",
        cli or "drun not found",
        "" if matches else "Activate the intended environment or use python -m drun.cli.",
    )
    missing = [name for name in REQUIRED if not installed(name)]
    check(
        "dependencies",
        "error" if missing else "ok",
        ", ".join(missing) or "available",
        "Reinstall Drun with its base dependencies." if missing else "",
    )
    contracts = installed("jsonschema")
    meets = contracts and re.match(r"^([0-9]+)\.([0-9]+)", contracts)
    ready = bool(meets and tuple(map(int, meets.groups())) >= (4, 20))
    check(
        "contracts",
        "ok" if ready else "warning",
        contracts or "optional dependency missing",
        "" if ready else 'Run python -m pip install "drun[contracts]" for contract validation.',
    )
    check(
        "bundle",
        "ok",
        bundle.origin,
        digest=bundle.digest,
        files=len(bundle.documents),
        version=bundle.version,
    )
    for target in selected:
        state = scan(target, bundle)
        row = state.describe()
        rows.append(row)
        status = state.status
        level = (
            "ok"
            if status in ("installed", "not_installed")
            else ("warning" if status in ("unmanaged", "outdated", "newer") else "error")
        )
        hint = MESSAGES.get(state.problem) or HINTS.get(status, "")
        check("installation", level, status, hint if level != "ok" else "", target=str(target.path))
        if state.problem:
            continue
        try:
            if state.exists and "SKILL.md" in state.hashes:
                valid = valid_entry(target, state.hashes)
                row["discoverable"] &= valid
                check(
                    "references",
                    "ok" if valid else "error",
                    str(target.path),
                    "" if valid else "Check SKILL.md name and relative references.",
                )
                active.append(target)
            if not writable(target.path.parent) or not writable(target.state):
                check("permissions", "warning", str(target.path), MESSAGES[6])
            if target.check(target.record("locks"), "file"):
                check("lock", "error", str(target.path), MESSAGES[9])
            transactions = target.state / "transactions"
            if target.check(transactions) and any(transactions.glob(target.key + "-*.stage")):
                check("staging", "error", str(transactions), MESSAGES[10])
        except (OSError, UnicodeError, SkillError):
            check("access", "error", str(target.path), MESSAGES[6])
    if not active:
        check("discovery", "warning", "No skill entry in the selected locations.", HINTS["not_installed"])
    for a in active:
        for b in active:
            if a.scope == "project" and b.scope == "user" and set(a.aliases) & set(b.aliases):
                check(
                    "duplicate",
                    "warning",
                    f"{a.path} and {b.path}",
                    "Check agent precedence before removing either copy.",
                )
    return {
        "checks": checks,
        "installations": rows,
        "agent_loaded": None,
        "warnings": sum(c["level"] == "warning" for c in checks),
        "errors": sum(c["level"] == "error" for c in checks),
    }

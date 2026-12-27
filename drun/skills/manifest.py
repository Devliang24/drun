"""Inspect the complete tree without reading hooks, configuration or file contents into logs."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .bundle import DOCUMENTS, LEGACY, NAME, Bundle, fingerprint
from .errors import SkillError
from .targets import Target, kind

FORMAT = "drun.skill.installation.v1"


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,9}){2}", value):
        raise SkillError(5)
    return tuple(map(int, value.split(".")))


def receipt(target):
    path = target.record()
    if not target.check(path, "file"):
        return None
    try:
        if path.stat().st_size > 131072:
            raise SkillError(5)
        item = json.loads(path.read_bytes())
        files = item["files"]
        version(item["version"])
        if (
            item["schema_version"] != FORMAT
            or item["name"] != NAME
            or any(item[k] != v for k, v in target.identity.items())
            or not isinstance(files, dict)
            or "SKILL.md" not in files
            or not files.keys() <= set(DOCUMENTS)
            or not all(re.fullmatch("[a-f0-9]{64}", h) for h in files.values())
            or fingerprint(files) != item["digest"]
        ):
            raise SkillError(5)
        return item
    except (KeyError, TypeError, ValueError, RecursionError):
        raise SkillError(5) from None


def inventory(root: Path):
    hashes, dirs = {}, []
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            name = path.relative_to(root).as_posix()
            mode = kind(path)
            if mode == "dir":
                pending.append(path)
                dirs.append(name)
            elif mode == "file":
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(65536), b""):
                        digest.update(block)
                hashes[name] = digest.hexdigest()
            else:
                raise SkillError(3 if mode == "linked" else 5)
    return hashes, sorted(dirs)


@dataclass
class Snapshot:
    target: Target
    status: str = "not_installed"
    record: dict | None = None
    hashes: dict = field(default_factory=dict)
    dirs: list = field(default_factory=list)
    modified: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    known_version: str | None = None
    problem: int | None = None
    exists: bool = False

    @property
    def owned(self):
        return self.record["files"] if self.record else {}

    def describe(self):
        return dict(
            **self.target.identity,
            path=str(self.target.path),
            agents=self.target.aliases,
            status=self.status,
            version=self.known_version,
            managed=bool(self.record),
            missing=self.missing,
            modified=self.modified,
            custom=sorted(self.hashes.keys() - set(self.owned or DOCUMENTS)),
            discoverable="SKILL.md" in self.hashes and "generic" not in self.target.aliases,
            agent_loaded=None,
        )


def scan(target: Target, bundle: Bundle, *, verifying=False):
    state = Snapshot(target)
    try:
        if target.check(target.record("transactions"), "file") and not verifying:
            raise SkillError(10)
        target.check(target.record("locks"), "file")
        target.check(target.state / "backups")
        state.record = receipt(target)
        state.exists = target.check(target.path)
        if state.exists:
            state.hashes, state.dirs = inventory(target.path)
        if state.record is None:
            if state.exists:
                state.status = "unmanaged"
                digest = fingerprint(state.hashes)
                state.known_version = bundle.version if digest == bundle.digest else LEGACY.get(digest)
            return state
        state.known_version = state.record["version"]
        state.missing = sorted(state.owned.keys() - state.hashes.keys())
        state.modified = sorted(
            n for n in state.owned.keys() & state.hashes.keys() if state.owned[n] != state.hashes[n]
        )
        if state.modified:
            state.status = "modified"
        elif state.missing:
            state.status = "incomplete"
        elif version(state.known_version) > version(bundle.version):
            state.status = "newer"
        elif version(state.known_version) < version(bundle.version) or state.owned != bundle.hashes:
            state.status = "outdated"
        else:
            state.status = "installed"
    except (SkillError, OSError) as exc:
        state.problem = exc.number if isinstance(exc, SkillError) else 6
        state.status = {3: "linked", 10: "recovery_required"}.get(state.problem, "conflict")
    return state

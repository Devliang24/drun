"""Map agent discovery rules to unique physical installation targets."""

from __future__ import annotations

import stat
from dataclasses import dataclass
from pathlib import Path

from .bundle import NAME, sha
from .errors import SkillError

SHARED = ".agents/skills"
RULES = {
    "project": {
        "shared": SHARED,
        "codex": SHARED,
        "pi": SHARED,
        "claude": ".claude/skills",
        "opencode": ".opencode/skills",
        "generic": ".drun-tools",
    },
    "user": {
        "shared": SHARED,
        "codex": SHARED,
        "pi": ".pi/agent/skills",
        "claude": ".claude/skills",
        "opencode": ".config/opencode/skills",
    },
}


def kind(path: Path) -> str:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing"
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        return "linked"
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        return "file"
    return "conflict"


def select_root(scope, explicit=None):
    home = Path.home()
    root = home if scope == "user" else Path(explicit or Path.cwd()).expanduser()
    if ".." in root.parts or kind(root) != "dir":
        raise SkillError(3)
    root = root.resolve()
    if scope == "project":
        if explicit is None:
            for folder in (root, *root.parents):
                if folder == home.resolve() or folder.parent == folder:
                    break
                if any(kind(folder / d) == "dir" for d in ("tcases", "tsuites")) and any(
                    kind(folder / m) == "file" for m in (".env", "dhook.py")
                ):
                    return folder
                if kind(folder / ".git") != "missing":
                    return folder
                if folder.name in ("tcases", "tsuites"):
                    root = folder.parent
        if root == home.resolve() or root.parent == root:
            raise SkillError(3)
    return root


@dataclass(frozen=True)
class Target:
    root: Path
    scope: str
    directory: str

    @property
    def path(self):
        return self.root / self.directory / NAME

    @property
    def aliases(self):
        return [a for a, d in RULES[self.scope].items() if d == self.directory]

    @property
    def identity(self):
        return {"scope": self.scope, "target": self.directory + "/" + NAME}

    @property
    def key(self):
        return sha(f"{self.scope}/{self.directory}/{NAME}".encode())[:24]

    @property
    def state(self):
        return self.root / ".drun/skills"

    def record(self, area="installations"):
        return self.state / area / (self.key + ".json")

    def check(self, path: Path, expected="dir"):
        relative = path.relative_to(self.root)
        if ".." in relative.parts or kind(self.root) != "dir":
            raise SkillError(3)
        current = self.root
        for part in relative.parts:
            current /= part
            actual = kind(current)
            if actual == "missing":
                return False
            if actual == "linked":
                raise SkillError(3)
            if actual != (expected if current == path else "dir"):
                raise SkillError(5)
        return True


def targets(agent=None, scope=None, project_root=None):
    if scope is not None and scope not in RULES or scope == "user" and project_root is not None:
        raise SkillError(1)
    result = []
    for level in [scope] if scope else RULES:
        dirs = RULES[level]
        paths = [dirs[agent]] if agent in dirs else ([] if agent is not None else dirs.values())
        if paths:
            if (
                scope is None
                and level == "project"
                and project_root is None
                and Path.cwd().resolve() in (Path.home().resolve(), Path(Path.cwd().anchor))
            ):
                continue
            root = select_root(level, project_root)
            result.extend(Target(root, level, d) for d in dict.fromkeys(paths))
    if not result:
        raise SkillError(1)
    return result

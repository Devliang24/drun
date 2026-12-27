"""Screen tracked files for local data and common credential formats without logging values."""
from pathlib import Path
import re
import subprocess
import sys


PRIVATE = {".env", ".drun", "outputs", ".opencode", "opencode.jsonc", "node_modules"}
SECRET = re.compile(
    rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    rb"(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|pypi-AgEI)[A-Za-z0-9_-]{28,}|"
    rb"AKIA[A-Z0-9]{16}"
)


def main():
    names = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    issues = []
    for name in filter(None, names):
        path = Path(name)
        if PRIVATE.intersection(path.parts) or path.name.startswith(".env."):
            issues.append(name)
        elif path.is_file() and not path.is_symlink() and SECRET.search(path.read_bytes()):
            issues.append(name)
    for name in issues:
        print(f"Review private file or credential pattern in {name}", file=sys.stderr)
    return int(bool(issues))


if __name__ == "__main__":
    sys.exit(main())

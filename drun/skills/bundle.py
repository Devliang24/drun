"""The source tree and wheel use the same allowlist and integrity checks."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

NAME = "drun-usage"
DOCUMENTS = (
    "SKILL.md",
    *(
        "references/" + stem + ".md"
        for stem in (
            "agent-usage",
            "anti-patterns",
            "cli-cheatsheet",
            "composition-and-reuse",
            "contracts",
            "debug-convert-export",
            "dsl-core",
            "execution-and-env",
            "maintenance",
            "recipes",
            "reports-and-outputs",
            "troubleshooting",
            "yaml-fields",
        )
    ),
)
# Reviewed upstream v10.2.0 documents, including the original contracts example.
LEGACY = {"9542e66b7ac8f993a6ed9d9568c381aab895b0ba592d309f513a6c33c389e73a": "10.2.0"}


def sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def fingerprint(hashes: dict[str, str]) -> str:
    return sha(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode("ascii"))


@dataclass(frozen=True)
class Bundle:
    version: str
    origin: str
    documents: dict[str, bytes]

    @property
    def hashes(self) -> dict[str, str]:
        return {name: sha(content) for name, content in self.documents.items()}

    @property
    def digest(self) -> str:
        return fingerprint(self.hashes)

    def manifest(self) -> dict:
        return {
            "schema_version": "drun.skill.bundle.v1",
            "name": NAME,
            "version": self.version,
            "drun_version": self.version,
            "files": self.hashes,
            "digest": self.digest,
        }


def read_bundle(root, version: str, origin: str) -> Bundle:
    if isinstance(root, Path) and root.is_symlink():
        raise ValueError("Linked skill directory")
    documents = {}
    for name in DOCUMENTS:
        node = root
        for part in name.split("/"):
            node = node.joinpath(part)
            if isinstance(node, Path) and node.is_symlink():
                raise ValueError("Linked skill resource")
        content = node.read_bytes()
        if not content.strip() or len(content) > 1024 * 1024:
            raise ValueError("Invalid document size")
        documents[name] = content
    text = documents["SKILL.md"].decode("utf-8")
    if not re.search(r"^name: drun-usage\s*$", text, re.MULTILINE):
        raise ValueError("Unexpected skill name")
    if not set(re.findall(r"references/[^\s)\x60\]]+?\.md", text)) <= documents.keys():
        raise ValueError("Unresolved skill reference")
    result = Bundle(version, origin, documents)
    if origin == "wheel" and json.loads(root.joinpath("manifest.json").read_bytes()) != result.manifest():
        raise ValueError("Invalid skill manifest")
    return result


def load_bundle() -> Bundle:
    from drun import __version__

    root = files("drun.skills").joinpath("_bundle")
    if root.is_dir():
        return read_bundle(root, __version__, "wheel")
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "build_skill.py").is_file() and (checkout / "pyproject.toml").is_file():
        return read_bundle(checkout / NAME, __version__, "checkout")
    raise ValueError("Skill resources not present")

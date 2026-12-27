"""Setuptools hook. Keep generated resources in build_lib, never in the checkout."""

from __future__ import annotations

import json
from pathlib import Path
from runpy import run_path

from setuptools.command.build_py import build_py

ROOT = Path(__file__).resolve().parent


class BuildSkill(build_py):
    def run(self) -> None:
        super().run()
        if self.editable_mode:
            return
        read = run_path(str(ROOT / "drun/skills/bundle.py"))["read_bundle"]
        bundle = read(ROOT / "drun-usage", self.distribution.get_version(), "checkout")
        target = Path(self.build_lib) / "drun/skills/_bundle"
        for name, content in bundle.documents.items():
            file = target / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
        (target / "manifest.json").write_text(json.dumps(bundle.manifest(), sort_keys=True), encoding="utf8")

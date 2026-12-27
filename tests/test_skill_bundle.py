from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from drun import __version__
from drun.skills.bundle import DOCUMENTS, load_bundle, read_bundle


class SkillBundleTests(TestCase):
    def test_checkout_allowlist_and_manifest(self):
        bundle = load_bundle()
        self.assertEqual(bundle.version, __version__)
        self.assertEqual(set(bundle.documents), set(DOCUMENTS))
        self.assertIn("SKILL.md", bundle.documents)
        root = Path(__file__).resolve().parents[1] / "drun-usage"
        self.assertEqual(set(DOCUMENTS), {p.relative_to(root).as_posix() for p in root.rglob("*.md")})
        with TemporaryDirectory() as tmp:
            for name, data in bundle.documents.items():
                file = Path(tmp, name)
                file.parent.mkdir(exist_ok=True, parents=True)
                file.write_bytes(data)
            Path(tmp, "manifest.json").write_text(json.dumps(bundle.manifest()), encoding="utf8")
            self.assertEqual(read_bundle(Path(tmp), bundle.version, "wheel").digest, bundle.digest)
            file.write_bytes(data + b" changed")
            with self.assertRaises(ValueError):
                read_bundle(Path(tmp), bundle.version, "wheel")
            file.unlink()
            with self.assertRaises(OSError):
                read_bundle(Path(tmp), bundle.version, "wheel")

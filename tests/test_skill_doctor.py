from pathlib import Path
from unittest.mock import patch

from drun.skills import doctor
from drun.skills.manager import manage
from drun.skills.targets import targets
from tests.test_skill_install import Project


class DoctorTests(Project):
    def test_readonly_optional_strict(self):
        (self.root / "dhook.py").write_text("raise AssertionError")
        (self.root / ".env").write_text("hidden-example")
        with patch.object(doctor, "installed", side_effect=lambda n: None if n == "jsonschema" else "1.0"):
            report = self.call("doctor")["data"]
            self.assertIn("contracts", [c["name"] for c in report["checks"] if c["level"] == "warning"])
            self.assertNotIn("hidden-example", str(report))
            self.call("doctor", "--strict", code=1)
        self.assertFalse(self.t.state.exists())

    def test_corrupt_references_and_locks(self):
        self.call("install")
        p = self.t.record("locks")
        p.write_text("dead")
        self.assertGreater(self.call("doctor", code=1)["data"]["errors"], 0)
        p.unlink()
        entry = self.t.path / "SKILL.md"
        entry.write_bytes(entry.read_bytes() + b" references/missing.md")
        self.assertFalse(self.call("doctor", code=1)["data"]["installations"][0]["discoverable"])

    def test_duplicates(self):
        self.call("install")
        home = self.root / "testhome"
        home.mkdir()
        with patch.object(Path, "home", return_value=home):
            items = targets("codex", project_root=self.root)
            manage("install", items[1], self.b)
            data = doctor.diagnose(self.b, items, self.b.version)
            self.assertIn("duplicate", [c["name"] for c in data["checks"]])

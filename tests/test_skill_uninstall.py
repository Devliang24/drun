from unittest.mock import patch

from drun.skills import storage
from drun.skills.manager import manage
from drun.skills.manifest import inventory
from tests.test_skill_install import Project


class UninstallTests(Project):
    def test_confirmation_scope_and_preservation(self):
        self.call("install")
        sibling = self.t.path.parent / "other"
        sibling.mkdir()
        other = sibling / "SKILL.md"
        other.write_text("other")
        custom = self.t.path / "references/local.md"
        custom.write_bytes(b"local")
        stamp = inventory(self.root)
        self.call("uninstall", "--dry-run")
        self.call("uninstall", code=1)
        self.call("uninstall", "--agent", "pi", "--yes", code=1)
        self.assertEqual(stamp, inventory(self.root))
        data = self.call("uninstall", "--agent", "shared", "--yes")["data"]
        self.assertEqual(len(data["files"]["removed"]), 14)
        self.assertFalse(self.t.record().exists())
        self.assertEqual(custom.read_bytes(), b"local")
        self.assertEqual(other.read_text(), "other")
        self.assertFalse((self.t.path / "SKILL.md").exists())
        self.call("uninstall", "--yes", code=1)

    def test_nonshared_and_edits(self):
        self.call("install", "--agent", "claude")
        self.call("uninstall", "--agent", "claude", "--yes")
        self.assertFalse((self.root / ".claude/skills/drun-usage").exists())
        self.call("install")
        (self.t.path / "SKILL.md").write_text("changes")
        self.call("uninstall", "--yes", "--agent", "shared", code=1)
        self.assertTrue(self.t.record().exists())

    def test_interruption_restores_both(self):
        self.call("install")
        original = storage.scan

        def interrupt(*args, **kw):
            if not self.t.record().exists():
                raise KeyboardInterrupt()
            return original(*args, **kw)

        with patch.object(storage, "scan", side_effect=interrupt):
            self.assertRaises(KeyboardInterrupt, manage, "uninstall", self.t, self.b, yes=True)
        self.assertEqual(self.call("list")["data"]["installations"][0]["status"], "installed")
        self.assertFalse(self.t.record("locks").exists())

from unittest.mock import patch

from drun.skills import storage
from drun.skills.bundle import Bundle
from drun.skills.errors import SkillError
from drun.skills.manager import manage
from drun.skills.manifest import inventory
from tests.test_skill_install import Project


class UpdateTests(Project):
    def setUp(self):
        super().setUp()
        self.docs = self.b.documents.copy()
        self.name = "references/contracts.md"
        self.docs.pop(self.name)
        self.docs["SKILL.md"] += b"\nOld"
        self.old = Bundle("1.0.0", "checkout", self.docs)
        manage("install", self.t, self.old)
        self.entry = self.t.path / "SKILL.md"
        self.custom = self.t.path / "custom/rules.txt"
        self.custom.parent.mkdir()
        self.custom.write_bytes(b"preserve")

    def test_upgrade_repair_and_rollback_block(self):
        kept = self.t.path / "references/recipes.md"
        stamp = kept.stat().st_mtime_ns
        self.call("install", code=1)
        plan = self.call("update", "--dry-run")["data"]["files"]
        self.assertEqual(plan["added"], [self.name])
        self.assertEqual(plan["updated"], ["SKILL.md"])
        self.assertEqual(self.entry.read_bytes(), self.docs["SKILL.md"])
        self.assertEqual(self.call("update")["data"]["status"], "installed")
        self.assertEqual(self.custom.read_bytes(), b"preserve")
        self.assertEqual(kept.stat().st_mtime_ns, stamp)
        self.assertFalse(self.call("update")["data"]["changed"])
        self.assertRaises(SkillError, manage, "update", self.t, self.old)
        self.entry.unlink()
        self.call("update", code=1)
        self.call("update", "--repair")
        self.assertEqual(self.entry.read_bytes(), self.b.documents["SKILL.md"])

    def test_collision_and_local_edit(self):
        p = self.t.path / self.name
        p.write_text("private")
        self.call("update", code=1)
        self.assertEqual(self.entry.read_bytes(), self.docs["SKILL.md"])
        p.unlink()
        self.entry.write_text("mine")
        self.call("update", "--repair", code=1)
        self.assertFalse(p.exists())
        self.assertEqual(self.entry.read_text(), "mine")

    def test_failure_after_switch(self):
        old = inventory(self.t.path), self.t.record().read_bytes()
        original = storage.write_json

        def fail(path, data):
            if path == self.t.record():
                raise OSError()
            return original(path, data)

        with patch.object(storage, "write_json", side_effect=fail):
            self.assertRaises(OSError, manage, "update", self.t, self.b)
        self.assertEqual(old, (inventory(self.t.path), self.t.record().read_bytes()))
        self.assertFalse(self.t.record("transactions").exists())

    def test_removed_upstream(self):
        newer = Bundle("21.0.0", "wheel", {**self.docs})
        del newer.documents["references/recipes.md"]
        manage("update", self.t, newer)
        self.assertFalse((self.t.path / "references/recipes.md").exists())
        self.assertTrue(self.custom.exists())

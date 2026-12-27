import json
import os
from pathlib import Path
from unittest.mock import patch

from drun.skills.bundle import fingerprint
from drun.skills.errors import SkillError
from drun.skills.manager import manage
from drun.skills.manifest import inventory, scan
from drun.skills.storage import locked
from drun.skills.targets import targets
from tests.test_skill_install import Project


class SafetyTests(Project):
    def test_concurrent_alias_and_permission(self):
        with locked(self.t):
            err = self.call("install", "--agent", "pi", code=1)["error"]
            self.assertEqual(err["code"], "DRUN-SKILL-009")
            self.assertFalse(self.t.path.exists())
        with patch.object(Path, "mkdir", side_effect=PermissionError("sensitive-example")):
            result = self.call("install", code=2)
            self.assertNotIn("sensitive-example", str(result))
        self.assertFalse(self.t.path.exists())

    def test_corrupt_ownership_even_with_digest(self):
        self.call("install")
        p = self.t.path / "private.md"
        p.write_bytes(b"keep")
        base = json.loads(self.t.record().read_bytes())
        for name in ("../other", "private.md", "/tmp/drun-other", "references/../SKILL.md", "C:\\path"):
            data = base.copy()
            data["files"] = dict(base["files"], **{name: inventory(self.t.path)[0]["private.md"]})
            data["digest"] = fingerprint(data["files"])
            self.t.record().write_text(json.dumps(data))
            self.call("uninstall", "--yes", code=1)
            self.assertEqual(p.read_bytes(), b"keep")
        base["scope"] = "user"
        self.t.record().write_text(json.dumps(base))
        self.call("update", code=1)

    def test_links_and_special_files(self):
        self.call("install")
        outside = self.root / "outside"
        outside.write_text("keep")
        path = self.t.path / "references/recipes.md"
        path.unlink()
        os.link(outside, path)
        self.call("update", "--repair", code=1)
        path.unlink()
        try:
            path.symlink_to(outside)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.call("uninstall", "--yes", code=1)
        self.assertEqual(outside.read_text(), "keep")
        path.unlink()
        if hasattr(os, "mkfifo"):
            os.mkfifo(path)
            self.assertEqual(scan(self.t, self.b).status, "conflict")

    def test_state_link_and_journal(self):
        outside = self.root / "outside"
        outside.mkdir()
        link = self.root / ".drun"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.call("install", code=1)
        self.assertFalse(list(outside.iterdir()))
        link.unlink()
        journal = self.t.record("transactions")
        journal.parent.mkdir(parents=True)
        journal.write_text("partial")
        self.assertEqual(self.call("install", code=1)["error"]["code"], "DRUN-SKILL-010")
        self.assertEqual(journal.read_text(), "partial")

    def test_user_and_project_are_independent(self):
        home = self.root / "user with spaces"
        home.mkdir()
        with patch.object(Path, "home", return_value=home):
            for item in targets(project_root=self.root):
                manage("install", item, self.b)
                self.assertEqual(scan(item, self.b).status, "installed")
            self.assertRaises(SkillError, targets, "shared", "project", home)
            self.assertRaises(SkillError, targets, "shared", "project", self.root / "unseen")
            with patch.object(Path, "cwd", return_value=home):
                self.assertEqual({t.scope for t in targets()}, {"user"})
                self.assertRaises(SkillError, targets, "shared", "project")

    def test_recheck_after_lock(self):
        self.call("install")
        path = self.t.path / "SKILL.md"

        def confirm(info, changes):
            path.write_bytes(b"edited during confirmation")
            return True

        with self.assertRaises(SkillError) as caught:
            manage("uninstall", self.t, self.b, confirm=confirm)
        self.assertEqual(caught.exception.number, 9)
        self.assertEqual(path.read_bytes(), b"edited during confirmation")

    def test_os_write_protection(self):
        if os.name == "nt":
            self.call("install")
            entry = self.t.path / "SKILL.md"
            # An open file without delete sharing can prevent directory renames.
            # Both permitted rename and clean rollback must leave a consistent tree.
            with entry.open("rb") as handle:
                try:
                    manage("uninstall", self.t, self.b, yes=True)
                except PermissionError:
                    self.assertEqual(scan(self.t, self.b).status, "installed")
                    self.assertEqual(handle.read(), self.b.documents["SKILL.md"])
                else:
                    self.assertEqual(scan(self.t, self.b).status, "not_installed")
            return
        self.t.path.parent.mkdir(parents=True)
        self.t.path.parent.chmod(0o555)
        try:
            if os.access(self.t.path.parent, os.W_OK):
                self.skipTest("Privileged account bypasses mode bits")
            checks = self.call("doctor")["data"]["checks"]
            self.assertTrue(any(c["name"] == "permissions" for c in checks))
            self.assertEqual(self.call("install", code=2)["error"]["code"], "DRUN-SKILL-006")
            self.assertFalse(self.t.path.exists())
            self.assertFalse(self.t.record().exists())
        finally:
            self.t.path.parent.chmod(0o755)

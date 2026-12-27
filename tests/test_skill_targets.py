import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from drun.skills.bundle import NAME, load_bundle
from drun.skills.errors import SkillError
from drun.skills.manifest import scan
from drun.skills.targets import targets


class TargetTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        home = patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        self.bundle = load_bundle()

    def test_rules(self):
        items = targets(project_root=self.root)
        self.assertEqual(len(items), 8)
        self.assertEqual(items[0].aliases, ["shared", "codex", "pi"])
        self.assertEqual(items[-1].path, self.home / ".config/opencode/skills" / NAME)
        self.assertEqual(targets("pi", "user")[0].path, self.home / ".pi/agent/skills" / NAME)
        for args in [
            ("generic", "user"),
            ("bad", "project"),
            ("pi", "other"),
            ("pi", "project", self.home),
            ("pi", "user", self.root),
        ]:
            self.assertRaises(SkillError, targets, *args)

    def test_project_boundary(self):
        (self.root / "tcases").mkdir()
        (self.root / "dhook.py").write_text("raise AssertionError")
        sub = self.root / "app"
        sub.mkdir()
        with patch.object(Path, "cwd", return_value=sub):
            self.assertEqual(targets()[0].root, self.root)
            (sub / ".git").mkdir()
            self.assertEqual(targets()[0].root, sub)

    def test_read_only_and_corrupt_record(self):
        t = targets("codex", "project", self.root)[0]
        self.assertEqual(scan(t, self.bundle).status, "not_installed")
        self.assertFalse(t.state.exists())
        t.path.mkdir(parents=True)
        self.assertEqual(scan(t, self.bundle).status, "unmanaged")
        t.record().parent.mkdir(parents=True)
        t.record().write_text(json.dumps({"files": {"../escape": "bad"}}))
        self.assertEqual(scan(t, self.bundle).status, "conflict")
        t.record("transactions").parent.mkdir(parents=True)
        t.record("transactions").touch()
        self.assertEqual(scan(t, self.bundle).status, "recovery_required")

    def test_link_parent(self):
        t = targets("shared", "project", self.root)[0]
        try:
            (self.root / ".agents").symlink_to(self.home, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.assertEqual(scan(t, self.bundle).status, "linked")
        self.assertEqual(list(self.home.iterdir()), [])

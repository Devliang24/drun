import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from drun.cli import app
from drun.skills.bundle import load_bundle
from drun.skills.targets import targets
from tests.cli_runner import CliRunner


class Project(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.t = targets("codex", "project", self.root)[0]
        self.b = load_bundle()

    def call(self, command, *flags, code=0):
        result = CliRunner().invoke(app, ["skill", command, "--json", "--project-root",
                                          str(self.root), "--scope", "project", *flags])
        self.assertEqual(result.exit_code, code, (result.output, result.exception))
        return json.loads(result.output)

    def manual(self):
        for n, data in self.b.documents.items():
            path = self.t.path / n
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


class InstallTests(Project):
    def test_install_list_and_alias(self):
        self.assertTrue(self.call("install", "--dry-run")["data"]["would_change"])
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertTrue(self.call("install", "--agent", "codex")["data"]["changed"])
        stamp = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        self.assertFalse(self.call("install", "--agent", "pi")["data"]["changed"])
        self.assertEqual(stamp, {p: p.stat().st_mtime_ns for p in self.root.rglob("*")})
        rows = self.call("list")["data"]["installations"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["status"], "installed")
        self.assertIsNone(rows[0]["agent_loaded"])

    def test_adopt(self):
        self.manual()
        self.call("install", code=1)
        file = self.t.path / "SKILL.md"
        file.write_bytes(b"local")
        self.call("install", "--adopt", code=1)
        self.assertFalse(self.t.state.exists())
        self.manual()
        self.assertEqual(self.call("install", "--adopt")["data"]["status"], "installed")
        self.assertEqual(json.loads(self.t.record().read_text())["origin"], "manual")

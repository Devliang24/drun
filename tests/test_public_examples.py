from pathlib import Path
import json
import re
from unittest import TestCase

from drun.cli import app
from tests.cli_runner import CliRunner

ROOT = Path(__file__).resolve().parents[1]


class PublicExampleTests(TestCase):
    def test_readme_health_is_the_exercised_file(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn((ROOT / "examples/tc_health.yaml").read_text(), text)
        blocks = re.findall(r"```yaml\n(.*?)```", text, re.S)
        self.assertGreater(len(blocks), 1)
        cli = CliRunner()
        with cli.isolated_filesystem():
            Path("tcases").mkdir()
            for name in ("tc_login", "tc_profile"):
                Path(f"tcases/{name}.yaml").write_text(blocks[0], encoding="utf-8")
            Path("data").mkdir()
            Path("data/users.csv").write_text("username,email\ndemo,demo@example.org\n")
            for i, block in enumerate(blocks):
                with self.subTest(example=i):
                    name = "ts_example.yaml" if "caseflow:" in block else "tc_example.yaml"
                    if not block.startswith("config:"):
                        block = "config: {name: Example}\n" + block
                    Path(name).write_text(block, encoding="utf-8")
                    result = cli.invoke(app, ["c", name, "--json"])
                    self.assertEqual(result.exit_code, 0, result.stdout)

    def test_preview_matches_demo(self):
        result = CliRunner().invoke(app, ["r", "examples", "-env-file", "examples/demo.env",
                                          "-dry-run", "--json", "-secrets", "mask"])
        self.assertEqual(result.exit_code, 0, result.stdout)
        plan = json.loads(result.stdout)["data"]["plan"]
        self.assertEqual(plan["case_instances_count"], 3)
        self.assertEqual(plan["http_requests_sent"], 0)

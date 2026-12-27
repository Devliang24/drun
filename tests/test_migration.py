from pathlib import Path
from unittest import TestCase

from drun.cli import app
from tests.cli_runner import CliRunner


class MigrationTests(TestCase):
    def test_removed_fields_are_reported(self):
        cli = CliRunner()
        with cli.isolated_filesystem():
            for field in ("repeat", "retry_backoff"):
                for block, target in (("steps", "request: {method: GET, path: /}"),
                                      ("caseflow", "invoke: test_read")):
                    with self.subTest(field=field, block=block):
                        filename = "tc_example.yaml" if block == "steps" else "ts_example.yaml"
                        Path(filename).write_text(
                            f"config: {{name: Example}}\n{block}:\n  - name: Read\n"
                            f"    {target}\n    {field}: 3\n", encoding="utf-8")
                        result = cli.invoke(app, ["c", filename, "--json"])
                        self.assertNotEqual(result.exit_code, 0)
                        self.assertIn(field, result.stdout)

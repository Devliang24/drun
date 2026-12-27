import json
from unittest.mock import patch

import jsonschema

from drun.cli import app
from drun.commands.schema import build_schema_payload
from tests.cli_runner import CliRunner
from tests.test_skill_install import Project


class ProtocolTests(Project):
    def test_schema_parser_and_runtime(self):
        data = build_schema_payload()["data"]
        self.assertEqual(len(data["commands"]["skill"]["commands"]), 5)
        schema = data["schemas"]["skill_envelope"]
        jsonschema.Draft202012Validator.check_schema(schema)
        for args in [
            ["bad"],
            ["install", "--agent", "unknown"],
            ["list", "--bad"],
            ["doctor", "--scope", "no"],
            ["update", "--force"],
            ["uninstall", "--bad"],
        ]:
            result = CliRunner().invoke(app, ["skill", *args, "--json"])
            self.assertEqual(result.exit_code, 2, result.output)
            jsonschema.validate(json.loads(result.output), schema)
        with patch("drun.commands.skill.load_bundle", side_effect=ValueError("must-not-log")):
            result = self.call("install", code=2)
            self.assertEqual(result["error"]["code"], "DRUN-SKILL-002")
            self.assertNotIn("must-not-log", str(result))
        for command in ["install", "update", "doctor", "list", "uninstall"]:
            jsonschema.validate(self.call(command, code=1 if command == "uninstall" else 0), schema)
        (self.t.path / "SKILL.md").write_text("custom")
        err = self.call("update", code=1)["error"]
        self.assertEqual(err["files"], ["SKILL.md"])
        self.assertEqual(err["code"], "DRUN-SKILL-004")

    def test_help_and_legacy_errors(self):
        for name in ("api", "coverage"):
            result = CliRunner().invoke(app, [name, "bad", "--json"])
            self.assertEqual(json.loads(result.output)["schema_version"], "drun.assets.v1")
        for cmd in ("install", "update", "list", "doctor", "uninstall"):
            result = CliRunner().invoke(app, ["skill", cmd, "--help"])
            self.assertEqual(result.exit_code, 0)
            self.assertIn("--agent", result.output)

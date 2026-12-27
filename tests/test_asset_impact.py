from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from drun.api.catalog import Catalog
from drun.cli import app
from drun.planning.impact import analyze
from tests.cli_runner import CliRunner
from tests.test_asset_catalog import project


@pytest.fixture
def repo(tmp_path, monkeypatch):
    doc = project(tmp_path)
    monkeypatch.chdir(tmp_path)
    Path("tcases/tc_read.yaml").write_text(
        "config: {name: read, base_url: 'http://localhost'}\nsteps:\n  - name: read\n    request: {api: jobs.get, path_params: {id: 42}, params: {limit: 1}}"
    )
    Path("tcases/tc_caller.yaml").write_text(
        "config: {name: caller}\nsteps:\n  - name: caller\n    invoke: tc_read"
    )
    Path("tsuites").mkdir()
    Path("tsuites/ts_call.yaml").write_text("config: {name: suite}\ncaseflow:\n  - invoke: tc_caller")
    for args in [
        ["init", "-q"],
        ["add", "api.json", "job.json", "tcases", "tsuites", "apis"],
        [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "fixture",
        ],
    ]:
        subprocess.run(["git", *args], check=True)
    return doc


def test_shared_schema(repo):
    Path("job.json").write_text('{"type":"object","properties":{"state":{"type":"number"}}}')
    r = analyze("tsuites", "HEAD")
    assert len(r["cases"][0]["dependency_path"]) == 3
    assert {c["risk"] for c in r["changes"]} >= {"breaking"}
    for cmd in [
        ["api", "impact"],
        ["api", "diff"],
        ["r", "tcases", "--impacted", "-dry-run"],
        ["r", "tcases", "--changed", "-dry-run"],
    ]:
        result = CliRunner().invoke(app, [*cmd, "--json"])
        assert result.exit_code == 0, result.stdout
        if "r" in cmd:
            assert json.loads(result.stdout)["data"]["plan"]["case_instances_count"] == (
                2 if "--impacted" in cmd else 1
            )


def test_description_and_deleted(repo):
    op = repo["paths"]["/jobs/{id}"]["get"]
    op["responses"]["200"]["description"] = "doc"
    Path("api.json").write_text(json.dumps(repo))
    assert not analyze("tcases", "HEAD")["cases"]
    op["operationId"] = "renamed"
    Path("api.json").write_text(json.dumps(repo))
    r = analyze("tcases", "HEAD")
    assert {c["status"] for c in r["cases"]} == {"invalid"}
    assert "jobs.renamed" in r["uncovered"]


def test_parameters(repo):
    repo["paths"]["/jobs/{id}"]["get"]["parameters"].append(
        {"name": "page", "in": "query", "schema": {"type": "integer"}, "required": True}
    )
    Path("api.json").write_text(json.dumps(repo))
    r = analyze("tcases", "HEAD")
    assert r["cases"][0]["missing"] == ["query/page"]
    assert r["changes"][0]["risk"] == "breaking"
    Path("tcases/tc_dynamic.yaml").write_text("steps: [{name: x, request: {method: GET, path: $url}}]")
    assert analyze("tcases", "HEAD")["unknown"] == 1


def test_direction(repo):
    from copy import deepcopy

    from drun.contracts.diff import differences

    a = Catalog(Path.cwd()).get("jobs.get")
    b = deepcopy(a)
    a.definition["parameters"]["query"]["limit"]["schema"].update(enum=["a", "b"])
    b.definition["parameters"]["query"]["limit"]["schema"].update(enum=["b"])
    a.refs["ref0"]["properties"]["state"]["enum"] = ["a"]
    b.refs["ref0"]["properties"]["state"]["enum"] = ["a", "b"]
    b.method = "POST"
    b.path = "/v2"
    changes = differences(a, b)
    assert {c["risk"] for c in changes} == {"breaking", "potential"}
    assert any(c["field"] == "/method" for c in changes)

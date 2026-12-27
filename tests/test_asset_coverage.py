from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from drun.cli import app
from drun.coverage.evidence import metric
from tests.cli_runner import CliRunner
from tests.test_asset_catalog import project


def test_coverage(tmp_path, monkeypatch):
    doc = project(tmp_path)
    monkeypatch.chdir(tmp_path)
    for i in range(19):
        doc["paths"][f"/op/{i}"] = {"get": {"operationId": f"extra{i}", "responses": {"200": {}}}}
    Path("api.json").write_text(json.dumps(doc))
    for i in range(16):
        req = "jobs.get, path_params: {id: x}, params: {limit: 1}" if i == 0 else f"jobs.extra{i}"
        Path(
            f"tcases/tc_case{i}.yaml"
        ).write_text(f"""config: {{name: case{i}, base_url: "http://localhost"}}
steps:
  - name: get
    request: {{api: {req}}}
    check:
      - eq: [$.state, done]
""")

    def cli(*args):
        result = CliRunner().invoke(app, [*args, "--json"])
        assert result.exit_code == 0, result.stdout
        return json.loads(result.stdout)["data"]

    design = cli("coverage", "design")
    assert design["design"]["count"] == 16 and design["design"]["total"] == 20
    with patch(
        "drun.engine.http.HTTPClient.request",
        return_value={
            "status_code": 200,
            "headers": {"content-type": "application/json"},
            "body": {"state": "done", "extra": "PRIVATE"},
        },
    ):
        result = cli(
            "r",
            "tcases/tc_case0.yaml",
            "--record",
            "-report",
            "report.json",
            "-html",
            "report.html",
            "-allure-results",
            "allure",
        )
    summary = result["summary"]
    run = summary["run_id"]
    stored = cli("coverage", "report", "--run", run)
    assert (
        stored
        == summary["coverage"]
        == json.loads(Path("report.json").read_text())["summary"]["coverage"]
    )
    assert "PRIVATE" not in Path(f".drun/runs/{run}/coverage.json").read_text()
    assert "接口覆盖率" in Path("report.html").read_text()
    assert "接口契约" in Path("report.html").read_text()
    allure = json.loads(next(Path("allure").glob("*-result.json")).read_text())
    assert json.loads((Path("allure") / allure["attachments"][0]["source"]).read_text()) == stored
    metrics = stored["metrics"]
    assert metrics["sent"]["percent"] == 5 and metrics["received"]["count"] == 1
    assert metrics["fields"]["count"] == metrics["assertions"]["count"] == 1
    assert metrics["parameters"]["count"] == 2 and metrics["statuses"]["count"] == 1
    assert list(cli("coverage", "report", "--since", "7d").values()) == [stored]
    assert cli("coverage", "diff", "--base", run, "--head", run)["same_scope"]
    assert len(cli("coverage", "gaps", "--run", run)["sent"]) == 19
    assert (
        CliRunner().invoke(app, ["coverage", "report", "--run", run, "--min-sent", "90"]).exit_code == 1
    )
    assert metric([], [])["percent"] is None


def test_fixed_ratios(tmp_path):
    from drun.api.catalog import Catalog
    from drun.coverage.evidence import collect, summarize, universe
    from drun.models.report import CaseInstanceResult, StepResult

    doc = project(tmp_path)
    doc["paths"] = {
        f"/items/{i}": {"get": {"operationId": f"op{i}", "responses": {"200": {}}}} for i in range(20)
    }
    (tmp_path / "api.json").write_text(json.dumps(doc))
    cat = Catalog(tmp_path)
    steps = [
        StepResult(
            name=str(i),
            status="passed" if i < 9 else "failed",
            checks=[dict(check="status_code", comparator="eq", expect=200, actual=200, passed=i < 9)],
            response={"status_code": 200 if i < 11 else None},
            contract={
                "api_id": f"jobs.op{i}",
                "sent": i < 12,
                "request": {"checked": [], "violations": []},
                "response": {"status": "passed" if i < 10 else "skipped"},
            },
        )
        for i in range(16)
    ]
    steps[1].attempts = [steps[0]]
    parent = StepResult(name="invoke", status="failed", sub_steps=steps)
    hit, unknown = collect(cat, [CaseInstanceResult(name="sample", status="failed", steps=[parent])])
    result = summarize(universe(cat), hit, unknown)["metrics"]
    assert [result[k]["count"] for k in ["sent", "received", "contract", "passed"]] == [12, 11, 10, 9]

"""End-to-end checks that never leave loopback or transmit credentials."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from drun.api.catalog import Catalog
from drun.cli import app
from drun.loader.yaml_loader import load_yaml_file
from drun.utils.errors import LoadError
from tests.cli_runner import CliRunner
from tests.test_asset_catalog import project


def cli(*args, code=0):
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == code, (result.exception, result.stdout[:640])
    return json.loads(result.stdout)


def test_command_context_isolation(tmp_path, monkeypatch):
    from drun.api.binding import catalogs, policy_override

    project(tmp_path)
    monkeypatch.chdir(tmp_path)
    outer = {tmp_path.resolve(): None}
    token = catalogs.set(outer)
    prior = policy_override.set("off")
    try:
        case = Path("tcases/tc_item.yaml")
        case.write_text("steps: [{name: read, request: {api: jobs.get, path_params: {id: x}}}]")
        result = cli("r", str(case), "-dry-run", "--contract", "strict", code=2)
        assert result["error"]["type"] == "validation_error"
        assert "/limit" in result["error"]["message"]
        assert catalogs.get() is outer and policy_override.get() == "off"
        error = cli("coverage", "report", "--min-sent", "101", code=2)
        assert error["schema_version"] == "drun.assets.v1" and not error["ok"]
        assert catalogs.get() is outer and policy_override.get() == "off"
    finally:
        catalogs.reset(token)
        policy_override.reset(prior)


def test_onboarding(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("tcases").mkdir()
    Path("contracts").mkdir()
    Path("contracts/test.yaml").write_text("""swagger: "2.0"
paths:
  /jobs:
    post:
      operationId: add
      parameters:
        - in: body
          name: job
          required: true
          schema: {$ref: "#/definitions/Input"}
      responses:
        201:
          description: ok
          schema: {type: integer}
definitions:
  Input:
    type: object
    required: [amount]
    properties:
      amount: {type: integer, minimum: 0}
""")
    args = ["api", "import", "contracts/test.yaml"]
    assert cli(*args)["data"]["added"] == ["test.add"]
    assert not Path("apis").exists()
    cli(*args, "--apply")
    cli(*args, "--apply")
    text = cli("api", "scaffold", "test.add")["data"]["yaml"]
    Path("tcases/tc_sample.yaml").write_text(text)
    assert cli("c", "tcases")["outcome"] == "passed"
    assert len(cli("api", "refs", "test.add")["data"]) == 1
    assert cli("api", "show", code=2)["ok"] is False
    assert cli("api", "check")["schema_version"] == "drun.assets.v1"
    assert "assets_envelope" in cli("schema")["data"]["schemas"]


def test_overrides_and_header(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "apis").mkdir()
    Path("apis/catalog.yaml").write_text("""version: 1
sources: [{namespace: v1, type: drun, path: manual.yaml}]
aliases: {old.get: v1.read}
overrides: [changes.yaml]
""")
    Path("manual.yaml").write_text(
        "apis: {read: {method: GET, path: /test, default_headers: {X-Page: demo, Accept: application/json}, responses: {200: {schema: {type: integer}}}}}"
    )
    Path("changes.yaml").write_text("apis: {v1.read: {deprecated: true}}")
    path = Path("tc_example.yaml")
    path.write_text("steps: [{name: read, request: {api: old.get, headers: {x-page: new}}}]")
    step = load_yaml_file(path)[0][0].steps[0]
    assert step.binding.op.definition["deprecated"]
    assert step.request.headers == {"x-page": "new", "Accept": "application/json"}
    Path("manual.yaml").write_text(Path("manual.yaml").read_text().replace("X-Page", "Authorization"))
    with pytest.raises(LoadError):
        Catalog(tmp_path)


def test_orders_and_stream(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project(tmp_path)
    calls = []

    class Service(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append((self.path, raw))
            if self.path == "/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                msg = b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: [DONE]\n\n'
            else:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                msg = b'{"error":"invalid"}'
            self.end_headers()
            self.wfile.write(msg)

    with HTTPServer(("127.0.0.1", 0), Service) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        Path("apis/catalog.yaml").write_text(
            "version: 1\nsources: [{namespace: store, type: drun, path: endpoints.yaml}]"
        )
        Path("endpoints.yaml").write_text("""apis:
  create:
    method: POST
    path: /orders
    requestBody:
      required: true
      content:
        application/json:
          schema:
            type: object
            properties:
              amount: {type: integer, minimum: 0}
    responses:
      "400": {schema: {type: object, required: [error]}}
  chat:
    method: POST
    path: /stream
    responses:
      "200":
        content: {text/event-stream: {}}
""")
        file = Path("tcases/tc_test.yaml")
        file.write_text(
            """config:
  name: receipt
  base_url: http://127.0.0.1:PORT
  contract: {request: strict, response: strict}
steps:
  - name: deliberate bad amount
    request: {api: store.create, body: {amount: -1}}
    contract:
      expect_violations:
        - {location: body, path: /amount, keyword: minimum}
    check:
      - eq: [status_code, 400]
      - eq: [$.error, invalid]

  - name: bounded stream
    request: {api: store.chat, stream: true, stream_protocol: chat}
    contract:
      stream:
        events:
          message:
            required: true
            schema: {type: object, required: [choices]}
    check:
      - eq: [stream.completed, true]
      - eq: [stream.output_text_length, 5]
""".replace("PORT", str(server.server_port))
        )
        assert cli("c", "tcases")["ok"]
        assert cli("r", "tcases", "-dry-run")["ok"] and not calls
        result = cli("r", "tcases", "--all", "-secrets", "mask")
        server.shutdown()
        assert len(calls) == 2 and json.loads(calls[0][1])["amount"] == -1
        assert result["data"]["summary"]["coverage"]["metrics"]["contract"]["count"] == 2


def test_strict_dynamic_and_bad_schema(tmp_path, monkeypatch):
    project(tmp_path)
    monkeypatch.chdir(tmp_path)
    f = Path("tcases/tc_read.yaml")
    f.write_text(
        "steps: [{name: read, request: {api: jobs.get, path_params: {id: $id}, params: {limit: $limit}}}]"
    )
    assert cli("c", "tcases")["data"]["contracts"][0]["status"] == "deferred"
    Path("job.json").write_text('{"type":"wrong"}')
    assert cli("r", "tcases", "--contract", "strict", "-dry-run", code=2)["ok"] is False


def test_verifies_and_legacy_shape(tmp_path):
    from types import SimpleNamespace

    from drun.coverage.evidence import record
    from drun.models.report import StepResult
    from drun.planning.planner import ExecutionPlan

    project(tmp_path)
    assert "contract" not in StepResult(name="old", status="passed").model_dump()
    path = tmp_path / "tcases/tc_get.yaml"
    path.write_text("""steps:
  - name: read
    request: {api: jobs.get, path_params: {id: a}, params: {limit: 1}}
    contract:
      verifies: {/requestBody/required/x: field}
    check:
      - {id: field, eq: [$.state, done]}
""")
    step = load_yaml_file(path)[0][0].steps[0]
    obs = dict(mode="strict", status="passed", checked=[], violations=[])
    result = StepResult(
        name="read",
        status="passed",
        checks=[
            dict(
                assertion_id="field",
                check="$.state",
                comparator="eq",
                actual="done",
                expect="done",
                passed=True,
            )
        ],
        contract=dict(
            api_id="jobs.get",
            request=obs,
            response=obs,
            sent=True,
            verifies=step.binding.policy["verifies"],
        ),
    )
    r = record(
        Catalog(tmp_path),
        ExecutionPlan([], None, {}, {}),
        [SimpleNamespace(steps=[result])],
        None,
        [dict(api_id="jobs.get", field="/requestBody/required/x", risk="breaking")],
    )
    assert r["metrics"]["verified_breaking"]["count"] == 1
    path.write_text(path.read_text().replace("x: field", "x: absent"))
    with pytest.raises(LoadError):
        load_yaml_file(path)


def test_indentless_nested_checks_do_not_count_as_steps(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    case = Path("tc_example.yaml")
    case.write_text("""steps:
- name: read
  request: {method: GET, path: /items}
  check:
  - eq: [status_code, 200]
  - ge: [$.count, 0]
""")
    assert cli("c", str(case))["outcome"] == "passed"
    case.write_text(case.read_text() + "- name: sleep\n  sleep: 1\n")
    assert cli("c", str(case), code=2)["data"]["errors"][0]["code"] == "DRUN-YAML-014"


def test_source_lines_for_step_and_check_ids(tmp_path):
    case = tmp_path / "tc_example.yaml"
    case.write_text("""steps:
- id: S01
  name: read
  request: {method: GET, path: /items}
  check:
  - id: A01
    eq:
    - status_code
    - 200
  - id: A02
    ge: [$.count, 0]

- name: wait
  sleep: 1
""")
    read, wait = load_yaml_file(case)[0][0].steps
    assert (read.source_line, wait.source_line) == (2, 13)
    assert read.check_source_lines == {0: 6, 1: 10}

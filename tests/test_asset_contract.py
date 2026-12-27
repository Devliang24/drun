from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from drun.api.binding import Binding
from drun.api.catalog import Catalog
from drun.contracts.validation import inspect_request, inspect_response, preflight
from drun.utils.errors import LoadError
from tests.test_asset_catalog import project


@pytest.fixture
def step(tmp_path):
    project(tmp_path)
    op = Catalog(tmp_path).get("jobs.get")
    return SimpleNamespace(binding=Binding(op, None, dict(request="strict", response="strict")))


def res(step, body, status=200, mime="application/json"):
    return inspect_response(step, dict(raw_bytes=body, status_code=status, content_type=mime))


@pytest.mark.parametrize(
    "body,status,mime,keyword",
    [
        (b'{"state":"done"}', 200, "application/json", None),
        (b"{}", 200, "application/json", "required"),
        (b'{"state":42}', 200, "application/json", "type"),
        (b'{"state":"a","child":{}}', 200, "application/json", "required"),
        (b"null", 200, "application/json", "type"),
        (b"{", 200, "application/json", "invalid_json"),
        (b"{}", 200, "text/html", "media_type"),
        (b"", 404, "text/plain", None),
        (b"", 429, "text/plain", None),
        (b"{}", 500, "application/json", "status"),
    ],
)
def test_response(step, body, status, mime, keyword):
    result = res(step, body, status, mime)
    assert result["status"] == ("failed" if keyword else "passed"), result
    if keyword:
        assert result["violations"][0]["keyword"] == keyword
    if status in (404, 429):
        assert result["matched_status"] == "4XX"


def test_branches(step):
    d = step.binding.op.definition
    d["responses"].update({"204": {}, "default": {}, "404": d["responses"]["200"]})
    assert res(step, b"", 204)["status"] == "passed"
    assert res(step, b"", 500)["matched_status"] == "default"
    assert res(step, b"{}", 404)["status"] == "failed"
    node = d["responses"]["200"]["content"]["application/json"]
    node["schema"] = {"type": "array", "items": {"enum": [True, False]}}
    assert res(step, b'[true,"wrong"]')["violations"][0]["path"] == "/1"
    step.binding.op.dialect = "3.0"
    node["schema"] = {"type": "integer", "nullable": True}
    assert res(step, b"null")["status"] == "passed"
    node["schema"] = {"type": "bad"}
    with pytest.raises(LoadError):
        preflight(step.binding)


@pytest.mark.parametrize(
    "amount,keyword",
    [(None, "type"), ("a", "type"), (-1, "minimum"), (0, None), (3, None)],
)
def test_request(step, amount, keyword):
    b = step.binding
    b.op.definition["requestBody"] = {
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["amount"],
                    "properties": {"amount": {"type": "integer", "minimum": 0}},
                }
            }
        },
    }
    req = dict(path="/jobs/x")
    assert len(inspect_request(step, req)["violations"]) == 2
    req.update(params={"limit": "1"}, body={"amount": amount, "tags": [], "ok": False})
    result = inspect_request(step, req)
    assert result["status"] == ("failed" if keyword else "passed"), result
    b.policy.update(
        expect_violations=[dict(location="body", path="/amount", keyword=keyword or "minimum")]
    )
    assert inspect_request(step, req)["status"] == ("passed" if keyword else "failed")
    req.pop("params")
    assert inspect_request(step, req)["status"] == "failed"
    b.policy.update(request="warn", expect_violations=[])
    assert inspect_request(step, req)["status"] == "warning"
    req.update(params={"limit": "$limit"}, body={"amount": 1})
    assert inspect_request(step, req, preview=True)["status"] == "deferred"


def test_cli(tmp_path, monkeypatch):
    from unittest.mock import patch

    from drun.cli import app
    from tests.cli_runner import CliRunner

    project(tmp_path)
    monkeypatch.chdir(tmp_path)
    f = tmp_path / "tcases/tc_read.yaml"
    f.write_text(
        'config: {name: job, base_url: "http://localhost", contract: {response: strict, request: strict}}\nsteps:\n  - name: read\n    request: {api: jobs.get, path_params: {id: x}}'
    )

    def run(cmd):
        r = CliRunner().invoke(app, [cmd, str(f), "--json"])
        return json.loads(r.stdout)

    with patch(
        "drun.engine.http.HTTPClient.request",
        return_value={
            "status_code": 200,
            "body": {},
            "headers": {"content-type": "application/json"},
        },
    ) as send:
        assert run("c")["outcome"] == "failed"
        result = run("r")
        assert result["data"]["cases"][0]["steps"][0]["category"] == "request_contract", result
        send.assert_not_called()
        f.write_text(f.read_text().replace("path_params:", "params: {limit: 2}, path_params:"))
        result = run("r")
        assert result["data"]["cases"][0]["steps"][0]["category"] == "response_contract", result
        assert send.call_count == 1

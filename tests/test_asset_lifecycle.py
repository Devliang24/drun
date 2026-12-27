from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from drun.cli import app
from tests.cli_runner import CliRunner
from tests.test_asset_catalog import project


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    doc = project(tmp_path)
    op = doc["paths"]["/jobs/{id}"]["get"]
    op["responses"]["202"] = op["responses"]["200"]
    op["responses"]["200"]["content"]["text/event-stream"] = {}
    doc["paths"]["/jobs/{id}"]["post"] = dict(op, operationId="post")
    Path("api.json").write_text(json.dumps(doc))

    def go(extra, results, *args, api="jobs.get", nested=False):
        step = dict(
            name="read",
            request=dict(api=api, params=dict(limit=1), path_params=dict(id="item")),
        )
        step.update(extra)
        cfg = dict(
            name="read",
            base_url="http://localhost",
            contract=dict(request="strict", response="strict"),
        )
        path = Path("tcases/tc_read.yaml")
        path.write_text(yaml.safe_dump(dict(config=cfg, steps=[step])))
        if nested:
            path = Path("tcases/tc_parent.yaml")
            path.write_text(
                yaml.safe_dump(
                    dict(
                        config=cfg,
                        steps=[dict(name="invoke", invoke="tc_read", retry=2)],
                    )
                )
            )
        with patch("drun.engine.http.HTTPClient.request", side_effect=results) as send:
            r = CliRunner().invoke(app, ["r", str(path), "--json", *args])
            return send.call_count, json.loads(r.stdout)

    return go


def resp(body, status=200):
    return dict(status_code=status, body=body, headers={"content-type": "application/json"})


@pytest.mark.parametrize("nested", [False, True])
def test_no_duplicate_or_export(run, nested):
    count, r = run(
        dict(
            retry=3,
            extract={"taint": "$.taint"},
            response={"save_body_to": "wrong.txt"},
        ),
        [resp({"taint": "test"})],
        nested=nested,
        api="jobs.post",
    )
    assert count == 1 and r["outcome"] == "failed", r
    assert not r["data"]["cases"][0]["steps"][0]["extracts"]
    assert not Path("wrong.txt").exists() and "taint" not in Path(".env").read_text()


@pytest.mark.parametrize("mode,expected", [("each", 1), ("final", 2)])
def test_poll(run, mode, expected):
    count, r = run(
        dict(
            contract={"poll_scope": mode},
            poll=dict(interval="1ms", max_attempts=3, until=[dict(eq=["$.state", "done"])]),
        ),
        [resp({}, 202), resp({"state": "done"})],
    )
    assert count == expected, r
    assert r["outcome"] == ("passed" if expected == 2 else "failed"), r


def test_stream(run):
    r = dict(
        status_code=200,
        stream_events=[dict(event="message", data=4)],
        stream_summary=dict(completed=True),
        content_type="text/event-stream",
    )
    count, result = run(
        dict(
            request=dict(
                api="jobs.get",
                params=dict(limit=2),
                path_params=dict(id="x"),
                stream=True,
            ),
            contract=dict(stream=dict(events=dict(message=dict(schema={"type": "string"})))),
        ),
        [r],
    )
    assert count == 1 and result["outcome"] == "failed", result
    assert (
        result["data"]["cases"][0]["steps"][0]["contract"]["response"]["violations"][0]["location"]
        == "event"
    )


def test_drift(run):
    count, r = run({}, [resp({})], "--record")
    rid = r["data"]["summary"]["run_id"]
    Path("job.json").write_text('{"type":"array"}')
    count, r = run({}, [], "--rerun", rid)
    assert not count and r["outcome"] == "error"
    doc = json.loads(Path("api.json").read_text())
    item = doc["paths"]["/jobs/{id}"]
    item["delete"] = item.pop("get")
    Path("api.json").write_text(json.dumps(doc))
    count, r = run({}, [], "--rerun", rid)
    assert not count and r["outcome"] == "error"


def test_before_truncation(run):
    count, r = run(
        {},
        [resp({"extra": "a" * 1024, "state": "done"})],
        "--max-response-size",
        "64",
        "--all",
    )
    assert count == 1 and r["outcome"] == "passed", r
    step = r["data"]["cases"][0]["steps"][0]
    assert step["response"]["truncated"] and step["contract"]["response"]["status"] == "passed"

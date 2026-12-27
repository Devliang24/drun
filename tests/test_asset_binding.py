from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
import yaml

from drun.cli import app
from drun.loader.yaml_loader import load_yaml_file
from drun.planning.planner import ExecutionPlan
from drun.tasks.history import fingerprint
from drun.utils.errors import LoadError
from tests.cli_runner import CliRunner
from tests.test_asset_catalog import project


def test_equivalent(tmp_path, monkeypatch):
    project(tmp_path)
    monkeypatch.chdir(tmp_path)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.path, self.headers.get("X-Test")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"state":"done"}')

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        path = Path("tcases/tc_test.yaml")
        for mode in ("inline", "api", "contract"):
            req = dict(params={"limit": 1}, headers={"X-Test": "same"})
            step = dict(name="read", request=req, check=[dict(eq=["status_code", 200])])
            if mode == "api":
                req.update(api="jobs.get", path_params={"id": "$job"})
            else:
                req.update(method="GET", path="/jobs/a%2Fb")
            if mode == "contract":
                step["contract"] = {"api": "jobs.get"}
            path.write_text(
                yaml.safe_dump(
                    dict(
                        config=dict(
                            name="case",
                            variables={"job": "a/b"},
                            base_url=f"http://127.0.0.1:{server.server_port}",
                        ),
                        steps=[step],
                    )
                )
            )
            for args in (
                ["c", str(path)],
                ["r", str(path), "-dry-run"],
                ["r", str(path)],
            ):
                r = CliRunner().invoke(app, [*args, "--json"])
                assert r.exit_code == 0, r.stdout
                if "-dry-run" in args:
                    assert "/jobs/a%2Fb" in r.stdout
        server.shutdown()
        assert calls == [("/jobs/a%2Fb?limit=1", "same")] * 3


def test_signature(tmp_path):
    project(tmp_path)
    f = tmp_path / "tcases/tc_x.yaml"
    f.write_text(
        "config: {name: job}\nsteps:\n  - name: read\n    request: {api: jobs.get, path_params: {id: x}, params: {limit: 1}}"
    )

    def plan():
        c, m = load_yaml_file(f)
        return fingerprint(ExecutionPlan([(c[0], m, [{}])], None, {}, {}))

    a = plan()
    (tmp_path / "job.json").write_text('{"type":"integer"}')
    assert plan() != a
    f.write_text(f.read_text().replace("jobs.get", "jobs.missing"))
    with pytest.raises(LoadError, match="Unknown API"):
        plan()


def test_upload_and_auth(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    doc = project(tmp_path)
    doc["paths"] = {
        "/add": {"post": {"operationId": "add", "responses": {"201": {"description": "ok"}}}}
    }
    Path("api.json").write_text(json.dumps(doc))
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            boundary = self.headers.get("Content-Type", "").partition("boundary=")[2]
            if boundary:
                data = data.replace(boundary.encode(), b"boundary")
            calls.append((self.command, self.path, self.headers.get("Authorization"), data))
            self.send_response(201)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        Path("test.txt").write_text("upload data")
        for body in [
            dict(body={"count": 0, "ok": False}),
            dict(files={"file": "test.txt"}),
        ]:
            for mode in ("inline", "api", "contract"):
                req = dict(**body, headers={"Authorization": "Bearer synthetic"})
                step = dict(name="post", request=req, check=[dict(eq=["status_code", 201])])
                if mode == "api":
                    req.update(api="jobs.add")
                else:
                    req.update(method="POST", path="/add")
                if mode == "contract":
                    step["contract"] = {"api": "jobs.add"}
                f = Path("tcases/tc_add.yaml")
                f.write_text(
                    yaml.safe_dump(
                        dict(
                            config=dict(
                                name="create",
                                base_url=f"http://127.0.0.1:{server.server_port}",
                            ),
                            steps=[step],
                        )
                    )
                )
                r = CliRunner().invoke(app, ["r", str(f), "--json", "-secrets", "mask"])
                assert r.exit_code == 0, r.stdout
            assert calls[-1] == calls[-2] == calls[-3]
        server.shutdown()
        assert len(calls) == 6 and b"upload data" in calls[-1][-1]

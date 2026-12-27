from __future__ import annotations

import json
from pathlib import Path

import pytest

from drun.api.catalog import Catalog
from drun.cli import app
from drun.utils.errors import LoadError
from tests.cli_runner import CliRunner


def project(root):
    (root / "apis").mkdir()
    (root / "tcases").mkdir()
    (root / ".env").write_text("BASE_URL=http://localhost:8000")
    (root / "apis/catalog.yaml").write_text(
        "version: 1\nsources: [{namespace: jobs, path: api.json}]"
    )
    (root / "job.json").write_text(
        json.dumps(
            {
                "type": "object",
                "required": ["state"],
                "properties": {"state": {"type": "string"}, "child": {"$ref": "#"}},
            }
        )
    )
    op = {
        "operationId": "get",
        "parameters": [
            {
                "in": "query",
                "name": "limit",
                "required": True,
                "schema": {"type": "integer", "minimum": 1},
            }
        ],
        "responses": {
            "200": {"content": {"application/json": {"schema": {"$ref": "job.json"}}}},
            "4XX": {"description": "error"},
        },
    }
    doc = {
        "openapi": "3.1.0",
        "paths": {
            "/jobs/{id}": {
                "parameters": [
                    {
                        "in": "path",
                        "name": "id",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
                "get": op,
            }
        },
    }
    (root / "api.json").write_text(json.dumps(doc))
    return doc


def test_catalog(tmp_path, monkeypatch):
    doc = project(tmp_path)
    op = Catalog(tmp_path).get("jobs.get")
    assert list(op.definition["responses"]) == ["200", "4XX"]
    assert op.refs["ref0"]["properties"]["child"] == {"$ref": "#/$defs/ref0"}
    assert set(op.definition["parameters"]) == {"path", "query"}
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    for cmd in [["check"], ["list"], ["show", "jobs.get"], ["sync"]]:
        r = runner.invoke(app, ["api", *cmd, "--json"])
        assert json.loads(r.stdout)["ok"], r.stdout
    assert not Path("apis/catalog.lock.json").exists()
    assert runner.invoke(app, ["api", "sync", "--apply"]).exit_code == 0
    assert not json.loads(runner.invoke(app, ["api", "sync"]).stdout)["added"]
    doc["paths"]["/jobs/{id}"]["post"] = doc["paths"]["/jobs/{id}"]["get"]
    Path("api.json").write_text(json.dumps(doc))
    with pytest.raises(LoadError, match="Duplicate"):
        Catalog(tmp_path)


def test_manual(tmp_path):
    project(tmp_path)
    (tmp_path / "manual.yaml").write_text(
        "apis: {read: {method: get, path: /job, responses: {200: {schema: {type: integer}}}}}"
    )
    cat = Catalog(
        tmp_path,
        dict(
            version=1, sources=[dict(namespace="jobs", type="drun", path="manual.yaml")]
        ),
    )
    assert cat.get("jobs.read").definition["responses"]["200"]["content"]
    for ref in ("../escape.json", "https://example.com/schema", "absent.json", "#/bad"):
        (tmp_path / "job.json").write_text(json.dumps({"$ref": ref}))
        with pytest.raises(LoadError):
            Catalog(tmp_path)


def test_show_keeps_fallback_and_named_fields(tmp_path, monkeypatch):
    doc = project(tmp_path)
    monkeypatch.chdir(tmp_path)
    op = doc["paths"]["/jobs/{id}"]["get"]
    op["responses"]["default"] = {
        "description": "not part of the payload",
        "content": {
            "application/json": {
                "schema": {
                    "properties": {
                        "description": {"type": "string", "default": "hidden"},
                        "default": {"type": "integer", "example": 7},
                    }
                }
            }
        },
    }
    Path("api.json").write_text(json.dumps(doc))
    r = CliRunner().invoke(app, ["api", "show", "jobs.get", "--json"])
    assert r.exit_code == 0
    fallback = json.loads(r.stdout)["data"]["definition"]["responses"]["default"]
    assert "description" not in fallback
    assert fallback["content"]["application/json"]["schema"]["properties"] == {
        "description": {"type": "string"},
        "default": {"type": "integer"},
    }

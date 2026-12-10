import json
import sqlite3

import pytest
from starlette.testclient import TestClient

from okf_backend.api import create_app
from okf_core import WorkspaceRegistry

P = "/api/workspaces/work"


@pytest.fixture
def registry(tmp_path):
    reg = WorkspaceRegistry(tmp_path / "workspaces")
    reg.create("work")
    return reg


def client(registry, **kw):
    return TestClient(create_app(registry=registry, **kw))


def db(registry):
    return registry.root / "work" / ".okf" / "audit.db"


def rows(registry):
    con = sqlite3.connect(db(registry))
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM calls ORDER BY id")]
    finally:
        con.close()


def test_read_recorded(registry):
    assert client(registry).get(f"{P}/concepts").status_code == 200
    [r] = rows(registry)
    assert (r["source"], r["tool"], r["status"], r["ok"]) == ("rest", "GET /concepts", 200, 1)


def test_write_recorded_with_body_args(registry):
    resp = client(registry).post(
        f"{P}/concepts", json={"concept_id": "a", "frontmatter": {"type": "note"}, "body": "b" * 300}
    )
    assert resp.status_code == 201
    [r] = rows(registry)
    assert r["tool"] == "POST /concepts"
    assert r["status"] == 201
    assert json.loads(r["args"])["body"].endswith("…(+100 chars)")


def test_error_recorded(registry):
    assert client(registry).get(f"{P}/concepts/missing").status_code == 404
    [r] = rows(registry)
    assert r["tool"] == "GET /concepts/{concept_id:path}"
    assert (r["status"], r["ok"]) == (404, 0)
    assert "not found" in r["error"]
    assert json.loads(r["args"]) == {"concept_id": "missing"}


def test_read_only_refusal_recorded(registry):
    resp = client(registry, read_only=True).post(f"{P}/concepts", json={"concept_id": "a"})
    assert resp.status_code == 403
    [r] = rows(registry)
    assert (r["status"], r["ok"]) == (403, 0)


def test_query_params_in_args(registry):
    client(registry).get(f"{P}/search?q=hello&paths=a&paths=b")
    [r] = rows(registry)
    args = json.loads(r["args"])
    assert args["q"] == "hello"
    assert args["paths"] == ["a", "b"]


def test_registry_routes_not_recorded(registry):
    c = client(registry)
    c.get("/api/info")
    c.get("/api/workspaces")
    assert not db(registry).exists()


def test_unknown_workspace_no_crash(registry):
    resp = client(registry).get("/api/workspaces/nope/concepts")
    assert resp.status_code in (400, 404)
    assert list(registry.root.rglob("audit.db")) == []


def test_audit_flag_off(registry):
    client(registry, audit=False).get(f"{P}/concepts")
    assert not db(registry).exists()


def test_history_newest_first_and_not_recorded(registry):
    c = client(registry)
    c.get(f"{P}/concepts")
    c.get(f"{P}/concepts/missing")
    resp = c.get(f"{P}/history")
    assert resp.status_code == 200
    calls = resp.json()
    assert [h["tool"] for h in calls] == ["GET /concepts/{concept_id:path}", "GET /concepts"]
    assert calls[0]["ok"] is False and calls[0]["status"] == 404
    assert calls[0]["args"] == {"concept_id": "missing"}
    assert calls[1]["ok"] is True and calls[1]["result"]["count"] == 0
    assert len(rows(registry)) == 2  # reading the history added nothing


def test_history_filters_and_paging(registry):
    c = client(registry)
    for _ in range(3):
        c.get(f"{P}/concepts")
    c.get(f"{P}/concepts/missing")
    assert [h["ok"] for h in c.get(f"{P}/history?errors=1").json()] == [False]
    assert c.get(f"{P}/history?source=mcp").json() == []
    first = c.get(f"{P}/history?limit=2").json()
    older = c.get(f"{P}/history?limit=2&before={first[-1]['id']}").json()
    assert [h["id"] for h in first + older] == sorted((r["id"] for r in rows(registry)), reverse=True)


def test_history_empty_without_creating_db(registry):
    assert client(registry, audit=False).get(f"{P}/history").json() == []
    assert not db(registry).exists()


def test_unexpected_error_recorded_as_500(registry, monkeypatch):
    from okf_backend import operations

    def boom(*a, **kw):
        raise RuntimeError("embedding server down")

    monkeypatch.setattr(operations, "search_workspace", boom)
    resp = TestClient(create_app(registry=registry), raise_server_exceptions=False).get(f"{P}/search?q=x")
    assert resp.status_code == 500
    assert resp.json() == {"error": "internal error: RuntimeError: embedding server down"}
    [r] = rows(registry)
    assert (r["tool"], r["status"], r["ok"]) == ("GET /search", 500, 0)
    assert "embedding server down" in r["error"]

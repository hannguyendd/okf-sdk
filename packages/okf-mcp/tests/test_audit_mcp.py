import asyncio
import inspect
import json
import sqlite3
from types import SimpleNamespace

import pytest

from okf_core import WorkspaceRegistry
from okf_mcp import server
from okf_mcp.server import mcp

H = {"x-okf-workspace": "w"}


def _ctx(headers=None, client=None):
    request = SimpleNamespace(headers=headers) if headers is not None else None
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=request))
    if client is not None:
        ctx.session = SimpleNamespace(client_params=SimpleNamespace(clientInfo=client))
    return ctx


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OKF_HOME", str(tmp_path))
    monkeypatch.delenv("OKF_AUDIT", raising=False)
    monkeypatch.setattr(server, "_fixed_workspace", None)
    WorkspaceRegistry(tmp_path / "workspaces").create("w")
    return tmp_path


def run(coro):
    return asyncio.run(coro)


def db(home):
    return home / "workspaces" / "w" / ".okf" / "audit.db"


def rows(home):
    con = sqlite3.connect(db(home))
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM calls ORDER BY id")]
    finally:
        con.close()


def test_tool_call_recorded(home):
    run(server.add(_ctx(H), "notes/a", {"type": "note"}, "x"))
    run(server.get(_ctx(H), "notes/a"))
    rs = rows(home)
    assert [r["tool"] for r in rs] == ["add", "get"]
    assert all(r["source"] == "mcp" and r["ok"] == 1 for r in rs)
    args = json.loads(rs[0]["args"])
    assert set(args) == {"concept_id", "frontmatter", "body"}


def test_list_tool_named_list(home):
    run(server.list_(_ctx(H)))
    assert rows(home)[0]["tool"] == "list"


def test_failure_recorded_and_reraised(home):
    with pytest.raises(ValueError, match="not found"):
        run(server.get(_ctx(H), "missing"))
    [r] = rows(home)
    assert r["ok"] == 0
    assert "not found" in r["error"]


def test_unknown_workspace_no_db(home):
    with pytest.raises(ValueError, match="workspaces: w"):
        run(server.list_(_ctx({"x-okf-workspace": "nope"})))
    assert list((home / "workspaces").rglob("audit.db")) == []


def test_audit_disabled(home, monkeypatch):
    monkeypatch.setenv("OKF_AUDIT", "0")
    run(server.list_(_ctx(H)))
    assert not db(home).exists()


def test_audit_failure_does_not_break_call(home):
    db(home).mkdir(parents=True)
    out = run(server.list_(_ctx(H)))
    assert out["workspace"] == "w"


def test_schema_unchanged():
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    for name, fn in [("add", server.add), ("list", server.list_), ("search", server.search),
                     ("mkdir", server.mkdir), ("reindex", server.reindex)]:
        params = set(inspect.signature(fn).parameters) - {"ctx"}
        assert set(tools[name].inputSchema.get("properties", {})) == params


def test_client_info_recorded(home):
    client = SimpleNamespace(name="claude-code", version="1.2")
    run(server.list_(_ctx(H, client=client)))
    assert rows(home)[0]["client"] == "claude-code/1.2"


def test_call_through_fastmcp_recorded(home, monkeypatch):
    """FastMCP still injects ctx and validates args through the wrapper."""
    monkeypatch.setattr(server, "_fixed_workspace", "w")
    run(mcp.call_tool("list", {"prefix": "x"}))
    [r] = rows(home)
    assert r["tool"] == "list"
    assert json.loads(r["args"]) == {"type": None, "prefix": "x"}


def test_bad_settings_do_not_break_tools(home, monkeypatch):
    monkeypatch.setenv("OKF_EMBEDDING_MAX_CHARS", "abc")
    out = run(server.list_(_ctx(H)))
    assert out["workspace"] == "w"

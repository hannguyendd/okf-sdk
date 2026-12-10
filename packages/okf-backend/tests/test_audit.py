import datetime
import json
import multiprocessing
import sqlite3
from types import SimpleNamespace

import pytest

from okf_backend import audit
from okf_backend.settings import BackendSettings
from okf_core import WorkspaceRegistry


@pytest.fixture
def ws(tmp_path):
    return WorkspaceRegistry(tmp_path / "workspaces").create("w")


def rows(ws):
    con = sqlite3.connect(ws.path / ".okf" / "audit.db")
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM calls ORDER BY id")]
    finally:
        con.close()


def test_record_creates_db_and_row(ws):
    audit.record(
        ws, source="mcp", tool="get", args={"concept_id": "a"}, duration_ms=1.5,
        result={"id": "a", "frontmatter": {"type": "note"}, "body": "xyz", "links_to": []},
    )
    [row] = rows(ws)
    assert row["ok"] == 1
    assert row["source"] == "mcp"
    assert row["tool"] == "get"
    assert row["run_id"] == audit.RUN_ID
    assert row["duration_ms"] == 1.5
    assert json.loads(row["args"]) == {"concept_id": "a"}
    assert json.loads(row["result"]) == {"id": "a", "type": "note", "body_chars": 3}


def test_record_error(ws):
    audit.record(ws, source="mcp", tool="get", args={}, duration_ms=1, error=ValueError("boom"))
    [row] = rows(ws)
    assert row["ok"] == 0
    assert row["error"] == "ValueError: boom"
    assert row["result"] is None


def test_record_string_error_and_status(ws):
    audit.record(ws, source="rest", tool="GET /concepts", args={}, duration_ms=1,
                 error="not found: x", status=404)
    [row] = rows(ws)
    assert (row["ok"], row["error"], row["status"]) == (0, "not found: x", 404)


def test_truncate_long_string():
    assert audit.truncate("x" * 250) == "x" * 200 + "…(+50 chars)"
    assert audit.truncate("short") == "short"
    nested = audit.truncate({"a": ["y" * 201], "b": 3})
    assert nested == {"a": ["y" * 200 + "…(+1 chars)"], "b": 3}


def test_args_truncated(ws):
    audit.record(ws, source="mcp", tool="add", args={"body": "z" * 300}, duration_ms=1)
    [row] = rows(ws)
    assert json.loads(row["args"])["body"].endswith("…(+100 chars)")


def test_search_summary_drops_excerpts():
    hits = [{"kind": "dir", "dir": "a", "path": "a/_index.md", "score": 0.9, "excerpt": "e" * 50}]
    out = audit.summarize_result("search", {"workspace": "w", "hits": hits})
    assert out == {"count": 1, "hits": [{"path": "a/_index.md", "score": 0.9}]}
    # REST returns the bare list
    assert audit.summarize_result("GET /search", hits)["count"] == 1


def test_list_summary_samples_20():
    items = [{"id": f"c{i}"} for i in range(30)]
    out = audit.summarize_result("list", {"workspace": "w", "items": items})
    assert out["count"] == 30
    assert len(out["sample"]) == 20
    assert out["sample"][0] == "c0"


def test_generic_result_capped():
    out = audit.summarize_result("move", {"big": ["v" * 150] * 20})
    assert len(json.dumps(out)) < 1200


def test_tool_base_maps_rest_routes():
    assert audit.tool_base("GET /search") == "search"
    assert audit.tool_base("GET /concepts/{concept_id:path}") == "get"
    assert audit.tool_base("GET /concepts") == "list"
    assert audit.tool_base("GET /index") == "read_index"
    assert audit.tool_base("POST /move") == "POST /move"


def test_non_json_args(ws):
    audit.record(ws, source="mcp", tool="add",
                 args={"frontmatter": {"d": datetime.date(2026, 1, 1), "s": {1}}}, duration_ms=1)
    [row] = rows(ws)
    assert json.loads(row["args"])["frontmatter"]["d"] == "2026-01-01"


def test_record_swallows_errors(ws):
    (ws.path / ".okf" / "audit.db").mkdir()
    assert audit.record(ws, source="mcp", tool="get", args={}, duration_ms=1) is None


def test_no_local_path_skips():
    stub = SimpleNamespace(name="x", path=None)
    assert audit.record(stub, source="mcp", tool="get", args={}, duration_ms=1) is None
    assert audit.record(None, source="mcp", tool="get", args={}, duration_ms=1) is None


def test_timer_measures():
    with audit.Timer() as t:
        pass
    assert t.ms >= 0


def _writer(path, n):
    ws = SimpleNamespace(name="w", path=path)
    for _ in range(n):
        audit.record(ws, source="mcp", tool="get", args={}, duration_ms=1)


def test_concurrent_writers(ws):
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_writer, args=(ws.path, 50)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    assert len(rows(ws)) == 100


def test_settings_audit_flag(monkeypatch):
    monkeypatch.delenv("OKF_AUDIT", raising=False)
    assert BackendSettings(_env_file=None).audit is True
    monkeypatch.setenv("OKF_AUDIT", "0")
    assert BackendSettings(_env_file=None).audit is False



def test_concurrent_creation_of_fresh_db(tmp_path):
    """Several processes creating the same db at once lose no rows."""
    ctx = multiprocessing.get_context("spawn")
    for round_ in range(4):
        path = tmp_path / f"ws{round_}"
        (path / ".okf").mkdir(parents=True)
        procs = [ctx.Process(target=_writer, args=(path, 10)) for _ in range(4)]
        for p in procs:
            p.start()
        for p in procs:
            p.join()
        con = sqlite3.connect(path / ".okf" / "audit.db")
        assert con.execute("SELECT count(*) FROM calls").fetchone()[0] == 40
        con.close()

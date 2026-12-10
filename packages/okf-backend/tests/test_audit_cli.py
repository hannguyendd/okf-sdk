import json
import sqlite3

import pytest

from okf_backend import audit
from okf_backend.audit_cli import main
from okf_core import WorkspaceRegistry


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("OKF_HOME", str(tmp_path))
    return WorkspaceRegistry(tmp_path / "workspaces").create("w")


def rec(ws, tool="get", ms=1.0, **kw):
    audit.record(ws, source=kw.pop("source", "mcp"), tool=tool, args=kw.pop("args", {}),
                 duration_ms=ms, **kw)


def out_lines(capsys):
    return [line for line in capsys.readouterr().out.splitlines() if line.strip()]


def test_tail_filters(ws, capsys):
    rec(ws, "get")
    rec(ws, "get")
    rec(ws, "add", error=ValueError("bad"))
    assert main(["--workspace", "w", "tail", "--errors"]) == 0
    lines = out_lines(capsys)
    assert len(lines) == 1 and "add" in lines[0] and "bad" in lines[0]
    main(["--workspace", "w", "tail", "--tool", "get", "-n", "1"])
    assert len(out_lines(capsys)) == 1


def test_stats(ws, capsys):
    for ms in (10, 20, 30):
        rec(ws, "get", ms=ms)
    rec(ws, "add", error="x")
    assert main(["--workspace", "w", "stats"]) == 0
    text = capsys.readouterr().out
    get_line = next(line for line in text.splitlines() if line.split()[:1] == ["get"])
    cols = get_line.split()
    assert cols[1] == "3"          # calls
    assert cols[2] == "0.0%"       # errors
    assert cols[3] == "20.0"       # p50 ms
    add_line = next(line for line in text.splitlines() if line.split()[:1] == ["add"])
    assert add_line.split()[2] == "100.0%"


def _search(ws, query, scores):
    hits = [{"path": f"d{i}/_index.md", "score": s, "excerpt": "e"} for i, s in enumerate(scores)]
    rec(ws, "search", args={"query": query}, result={"workspace": "w", "hits": hits})


def test_searches_zero_hits_and_below(ws, capsys):
    _search(ws, "nothing", [])
    _search(ws, "weak", [0.2, 0.1])
    _search(ws, "strong", [0.9])
    main(["--workspace", "w", "searches", "--zero-hits"])
    lines = out_lines(capsys)
    assert len(lines) == 1 and "nothing" in lines[0]
    main(["--workspace", "w", "searches", "--below", "0.3"])
    text = capsys.readouterr().out
    assert "nothing" in text and "weak" in text and "strong" not in text


def test_export_jsonl(ws, capsys):
    rec(ws, "get")
    rec(ws, "list")
    main(["--workspace", "w", "export"])
    lines = out_lines(capsys)
    assert len(lines) == 2
    assert set(json.loads(lines[0])) == set(audit.COLUMNS)


def test_prune(ws, capsys):
    rec(ws, "get")
    rec(ws, "list")
    con = sqlite3.connect(audit.audit_db_path(ws))
    with con:
        con.execute("UPDATE calls SET ts = '2000-01-01T00:00:00.000+00:00' WHERE tool = 'get'")
    con.close()
    assert main(["--workspace", "w", "prune", "--older-than", "90d"]) == 0
    assert capsys.readouterr().out.strip() == "1"
    con = sqlite3.connect(audit.audit_db_path(ws))
    assert [r[0] for r in con.execute("SELECT tool FROM calls")] == ["list"]
    con.close()


def test_no_db_message(ws, capsys):
    assert main(["--workspace", "w", "tail"]) == 0
    assert "no audit records" in capsys.readouterr().out


def test_unknown_workspace(ws, capsys):
    assert main(["--workspace", "nope", "tail"]) == 2
    assert "workspaces: w" in capsys.readouterr().err


def test_bad_duration(ws, capsys):
    rec(ws, "get")
    assert main(["--workspace", "w", "stats", "--since", "soon"]) == 2

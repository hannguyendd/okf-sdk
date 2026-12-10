"""``okf-audit``: read a workspace's audit trail (``.okf/audit.db``).

    okf-audit --workspace NAME tail     [-n 50] [--tool T] [--source mcp|rest] [--errors]
    okf-audit --workspace NAME stats    [--since 7d]
    okf-audit --workspace NAME searches [--since 7d] [--zero-hits] [--below 0.3]
    okf-audit --workspace NAME export   [--since 7d]
    okf-audit --workspace NAME prune    --older-than 90d
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from okf_core import WorkspaceRegistry

from okf_backend import audit

_DURATION = re.compile(r"^(\d+)([dh])$")


def _cutoff(text: str | None) -> str | None:
    """``7d`` / ``12h`` -> ISO timestamp that long ago; ``ValueError`` if malformed."""
    if text is None:
        return None
    m = _DURATION.match(text.strip())
    if not m:
        raise ValueError(f"bad duration {text!r}: use e.g. 7d or 12h")
    n, unit = int(m.group(1)), m.group(2)
    delta = timedelta(days=n) if unit == "d" else timedelta(hours=n)
    return (datetime.now(timezone.utc) - delta).isoformat(timespec="milliseconds")


def _percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile of a non-empty list."""
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="okf-audit", description="Read a workspace's audit trail.")
    p.add_argument("--workspace", required=True, metavar="NAME")
    sub = p.add_subparsers(dest="command", required=True)

    t = sub.add_parser("tail", help="recent calls")
    t.add_argument("-n", type=int, default=50)
    t.add_argument("--tool")
    t.add_argument("--source", choices=["mcp", "rest"])
    t.add_argument("--errors", action="store_true", help="failed calls only")

    s = sub.add_parser("stats", help="per tool: calls, error rate, p50/p95 ms")
    s.add_argument("--since")

    q = sub.add_parser("searches", help="searches with their best score")
    q.add_argument("--since")
    q.add_argument("--zero-hits", action="store_true")
    q.add_argument("--below", type=float, metavar="SCORE")

    e = sub.add_parser("export", help="JSON lines on stdout")
    e.add_argument("--since")

    r = sub.add_parser("prune", help="delete old records")
    r.add_argument("--older-than", required=True)
    return p


def _rows(con, since: str | None, extra: str = "", params: tuple = ()) -> list[sqlite3.Row]:
    where, args = [], []
    if since:
        where.append("ts >= ?")
        args.append(since)
    if extra:
        where.append(extra)
        args.extend(params)
    sql = "SELECT * FROM calls" + (" WHERE " + " AND ".join(where) if where else "")
    return con.execute(sql + " ORDER BY id", args).fetchall()


def _tail(con, a) -> None:
    clauses, params = [], []
    if a.tool:
        clauses.append("tool = ?")
        params.append(a.tool)
    if a.source:
        clauses.append("source = ?")
        params.append(a.source)
    if a.errors:
        clauses.append("ok = 0")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = con.execute(f"SELECT * FROM calls{where} ORDER BY id DESC LIMIT ?", (*params, a.n)).fetchall()
    for r in reversed(rows):
        state = "ok " if r["ok"] else "ERR"
        line = f"{r['ts']}  {r['source']:<4}  {r['tool']:<34}  {state}  {r['duration_ms']:8.1f}ms  {r['args']}"
        if r["error"]:
            line += f"  !! {r['error']}"
        print(line)


def _stats(con, a) -> None:
    by_tool: dict[str, list[sqlite3.Row]] = {}
    for r in _rows(con, _cutoff(a.since)):
        by_tool.setdefault(r["tool"], []).append(r)
    print(f"{'tool':<34} {'calls':>6} {'errors':>7} {'p50_ms':>9} {'p95_ms':>9}")
    for tool, rows in sorted(by_tool.items(), key=lambda kv: -len(kv[1])):
        ms = [r["duration_ms"] for r in rows]
        err = 100.0 * sum(1 for r in rows if not r["ok"]) / len(rows)
        print(
            f"{tool:<34} {len(rows):>6} {err:>6.1f}% "
            f"{_percentile(ms, 50):>9.1f} {_percentile(ms, 95):>9.1f}"
        )


def _searches(con, a) -> None:
    for r in _rows(con, _cutoff(a.since), "ok = 1"):
        if audit.tool_base(r["tool"]) != "search":
            continue
        result = json.loads(r["result"] or "{}")
        hits = result.get("hits") or []
        scores = [h.get("score") for h in hits if isinstance(h.get("score"), (int, float))]
        top = max(scores) if scores else 0.0
        if a.zero_hits and hits:
            continue
        if a.below is not None and top >= a.below:
            continue
        args = json.loads(r["args"])
        query = args.get("query", args.get("q", ""))
        print(f"{r['ts']}  top={top:.2f}  hits={len(hits):<3} {query}")


def _export(con, a) -> None:
    for r in _rows(con, _cutoff(a.since)):
        print(json.dumps({k: r[k] for k in audit.COLUMNS}, ensure_ascii=False))


def _prune(con, a) -> None:
    with con:
        cur = con.execute("DELETE FROM calls WHERE ts < ?", (_cutoff(a.older_than),))
    print(cur.rowcount)


_COMMANDS = {"tail": _tail, "stats": _stats, "searches": _searches, "export": _export, "prune": _prune}


def main(argv: list[str] | None = None) -> int:
    a = _parser().parse_args(argv)
    reg = WorkspaceRegistry()
    try:
        known = reg.exists(a.workspace)
    except ValueError:
        known = False
    if not known:
        names = ", ".join(w.name for w in reg.list()) or "(none)"
        print(f"okf-audit: unknown workspace '{a.workspace}'; workspaces: {names}", file=sys.stderr)
        return 2
    path = audit.audit_db_path(reg.get(a.workspace))
    if path is None or not path.is_file():
        print("no audit records")
        return 0
    con = audit.connect(path)
    con.row_factory = sqlite3.Row
    try:
        _COMMANDS[a.command](con, a)
    except ValueError as exc:
        print(f"okf-audit: {exc}", file=sys.stderr)
        return 2
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

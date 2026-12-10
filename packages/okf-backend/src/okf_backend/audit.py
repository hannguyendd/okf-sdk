"""Audit trail: one row per MCP tool call / REST request in ``.okf/audit.db``.

Rows keep a *summary* of each call (long strings truncated, results reduced to
counts, ids and scores) so the trail can be analysed to improve the tooling
without copying the memory itself. Recording never raises: an audit failure
must not break the call it describes.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from okf_core import METADATA_DIR

log = logging.getLogger("okf_backend.audit")

RUN_ID = uuid.uuid4().hex
DB_FILENAME = "audit.db"
MAX_STR = 200
SAMPLE = 20
MAX_JSON = 1024
MAX_ERROR = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  id          INTEGER PRIMARY KEY,
  ts          TEXT NOT NULL,
  source      TEXT NOT NULL,
  tool        TEXT NOT NULL,
  client      TEXT,
  run_id      TEXT,
  ok          INTEGER NOT NULL,
  status      INTEGER,
  error       TEXT,
  duration_ms REAL NOT NULL,
  args        TEXT NOT NULL,
  result      TEXT
);
CREATE INDEX IF NOT EXISTS calls_ts   ON calls(ts);
CREATE INDEX IF NOT EXISTS calls_tool ON calls(tool);
PRAGMA user_version = 1;
"""

COLUMNS = (
    "id", "ts", "source", "tool", "client", "run_id", "ok", "status",
    "error", "duration_ms", "args", "result",
)

_REST_BASE = {
    "GET /search": "search",
    "GET /concepts/{concept_id:path}": "get",
    "GET /concepts": "list",
    "GET /index": "read_index",
    "GET /tree": "tree",
    "GET /dirs": "dirs",
}

_warned = False


def audit_db_path(workspace) -> Path | None:
    """``<workspace>/.okf/audit.db``, or ``None`` when the workspace is not local."""
    root = getattr(workspace, "path", None)
    return Path(root) / METADATA_DIR / DB_FILENAME if root is not None else None


def connect(path: Path) -> sqlite3.Connection:
    """Open (creating if needed) an audit database: WAL, 2 s busy timeout."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=2.0)
    # Switching a fresh db to WAL returns SQLITE_BUSY at once (no busy wait)
    # while another process is creating it too, so the setup is retried.
    deadline = time.monotonic() + 2.0
    while True:
        try:
            if con.execute("PRAGMA user_version").fetchone()[0] < 1:
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(_SCHEMA)
            return con
        except sqlite3.OperationalError:
            if time.monotonic() >= deadline:
                con.close()
                raise
            time.sleep(0.02)


def tool_base(tool: str) -> str:
    """The MCP-style name of a REST route (``GET /search`` -> ``search``)."""
    return _REST_BASE.get(tool, tool)


def truncate(value: Any) -> Any:
    """Recursively cut strings longer than ``MAX_STR`` characters."""
    if isinstance(value, str):
        if len(value) > MAX_STR:
            return value[:MAX_STR] + f"…(+{len(value) - MAX_STR} chars)"
        return value
    if isinstance(value, dict):
        return {k: truncate(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [truncate(v) for v in value]
    return value


def _dumps(value: Any) -> str:
    return json.dumps(value, default=str, ensure_ascii=False)


def _cap(value: Any) -> Any:
    text = _dumps(value)
    return {"truncated": text[:MAX_JSON]} if len(text) > MAX_JSON else value


def summarize_args(tool: str, args: dict) -> dict:
    return truncate(args)


def _unwrap(result: Any, key: str) -> Any:
    if isinstance(result, dict) and key in result and set(result) <= {key, "workspace"}:
        return result[key]
    return result


def _ident(item: Any) -> Any:
    if isinstance(item, dict):
        for k in ("id", "path", "dir"):
            if k in item:
                return item[k]
    return truncate(item)


def summarize_result(tool: str, result: Any) -> Any:
    base = tool_base(tool)
    if base == "search":
        hits = _unwrap(result, "hits")
        if isinstance(hits, list):
            return {
                "count": len(hits),
                "hits": [{"path": h.get("path"), "score": h.get("score")} for h in hits],
            }
    elif base == "get" and isinstance(result, dict):
        fm = result.get("frontmatter") or {}
        return {"id": result.get("id"), "type": fm.get("type"), "body_chars": len(result.get("body") or "")}
    elif base in ("list", "read_index", "dirs", "tree"):
        if base == "dirs":
            items = result.get("dirs") if isinstance(result, dict) else result
        elif base == "tree" and isinstance(result, dict):
            items = list(result.get("directories") or []) + list(result.get("concepts") or [])
        else:
            items = _unwrap(result, "items")
        if isinstance(items, list):
            return {"count": len(items), "sample": [_ident(i) for i in items[:SAMPLE]]}
    return _cap(truncate(result))


def _error_text(error: BaseException | str) -> str:
    text = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
    return text[:MAX_ERROR]


def record(
    workspace,
    *,
    source: str,
    tool: str,
    args: dict,
    duration_ms: float,
    result: Any = None,
    error: BaseException | str | None = None,
    status: int | None = None,
    client: str | None = None,
) -> None:
    """Append one call to the workspace's audit trail. Never raises."""
    global _warned
    try:
        path = audit_db_path(workspace) if workspace is not None else None
        if path is None:
            return
        ok = error is None
        row = (
            datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            source,
            tool,
            client,
            RUN_ID,
            1 if ok else 0,
            status,
            None if ok else _error_text(error),
            float(duration_ms),
            _dumps(summarize_args(tool, args)),
            _dumps(summarize_result(tool, result)) if ok else None,
        )
        con = connect(path)
        try:
            with con:
                con.execute(
                    "INSERT INTO calls (ts, source, tool, client, run_id, ok, status, error,"
                    " duration_ms, args, result) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    row,
                )
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - auditing must never break a call
        if not _warned:
            _warned = True
            log.warning("okf audit: could not record %s call: %s", tool, exc)


MAX_HISTORY = 200


def history(
    workspace,
    *,
    limit: int = 50,
    before: int | None = None,
    source: str | None = None,
    errors: bool = False,
    tool: str | None = None,
) -> list[dict]:
    """Newest-first audit rows (``args``/``result`` decoded, ``ok`` a bool).

    ``before`` pages back past a row id. Reading never creates the database:
    a workspace with no trail yet returns ``[]``."""
    path = audit_db_path(workspace)
    if path is None or not path.is_file():
        return []
    limit = max(1, min(int(limit), MAX_HISTORY))
    clauses, params = [], []
    if before is not None:
        clauses.append("id < ?")
        params.append(int(before))
    if source:
        clauses.append("source = ?")
        params.append(source)
    if errors:
        clauses.append("ok = 0")
    if tool:
        clauses.append("tool = ?")
        params.append(tool)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            f"SELECT * FROM calls{where} ORDER BY id DESC LIMIT ?", (*params, limit)
        ).fetchall()
    finally:
        con.close()

    def decode(text):
        if text is None:
            return None
        try:
            return json.loads(text)
        except ValueError:
            return text

    return [
        {
            **{k: r[k] for k in COLUMNS},
            "ok": bool(r["ok"]),
            "args": decode(r["args"]),
            "result": decode(r["result"]),
        }
        for r in rows
    ]


class Timer:
    """``with Timer() as t: ...`` then ``t.ms`` is the elapsed milliseconds."""

    def __enter__(self) -> "Timer":
        self._start = time.perf_counter()
        self.ms = 0.0
        return self

    def __exit__(self, *exc) -> None:
        self.ms = (time.perf_counter() - self._start) * 1000.0

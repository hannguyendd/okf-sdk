# OKF audit trail — design

Date: 2026-12-10
Status: draft, awaiting approval

## Intent

Record every call made against a workspace, through MCP or REST, so the owner
can look back and **improve the tooling and how agents use it**: which tools
fail and why, which are slow, which searches come back empty or weak, and
which call patterns are wasteful (five `get`s where one `read_index` would
do). It is an audit trail for analysis, not an undo log and not a replacement
for the per-directory `_log.md`.

## Goals

- One record per call, **reads included**, failures included (failures are the
  most useful records).
- Covers both entry points: every `okf-mcp` tool and every per-workspace
  `okf-backend` REST route.
- Detail level "2": arguments with long text truncated, plus a short result
  summary (e.g. search hit paths + scores), enough to diagnose a bad search or
  a wasteful pattern without copying the memory into the log.
- A CLI to read the trail back: filter, and summarize for improvement.
- Recording never fails, slows noticeably, or changes the result of a call.

## Non-goals

- Undo / replay of writes.
- Full request/response capture (level 3).
- A portal page for the trail (possible later; the CLI comes first).
- Linking records to a specific Claude Code session id (see "Left open").
- Auditing workspace-registry routes that are not about one workspace
  (`/api/info`, `GET/POST /api/workspaces`), static files, or okf-claude hooks
  that read storage directly.

## Anti-goals

- An audit failure (disk full, locked db, bad summarizer) breaking a tool call.
- The trail duplicating concept bodies — it must stay small.
- Audit rows leaking into the OKF bundle (validator, indexes, search, export).

## Constraints

- All workspace *content* I/O goes through `okf_core.Storage`; the trail is
  workspace *metadata* and lives in `.okf/`, like `vectors.db`, which is
  already a local SQLite file opened by path (`vector_store.workspace_db_path`).
- `Storage` has no append; rewriting a JSON-lines file per call would be O(n).
- Tests must use `root=` / `OKF_HOME`, never the real home.
- `okf-core` stays PyYAML-only, so the audit module lives in `okf-backend`
  (which both adapters already depend on).

## Approaches considered

- **A. Record at the two entry points with one shared audit module (chosen).**
  `okf_backend.audit` owns summarizing and writing; the MCP server wraps each
  tool, REST wraps its handler. Sees exactly what the caller sent and got,
  including failures before `operations` runs (unknown workspace, bad
  arguments), with real tool names and REST-only routes (`tree`, `overview`).
  Cost: two integration points to keep in step.
- **B. Record inside `operations`.** One place, but operations only receive a
  storage root, so workspace name and source would need a side channel; misses
  REST-only routes and early failures. Rejected.
- **C. A Claude Code `PostToolUse` hook in okf-claude.** Gets the session id
  free, but only sees Claude Code — not the portal or other MCP clients — and
  not server-side duration. Rejected.

Picked by the owner: **A**.

## Design

### Storage: `<workspace>/.okf/audit.db` (SQLite)

Chosen over JSON lines because `Storage` cannot append and SQLite makes the
CLI's aggregations (error rates, p95 latency, zero-hit searches) one query.
The CLI can export JSON lines. Only local workspaces (`workspace.path` not
`None`) are audited; others are silently skipped, mirroring `vectors.db`.
`.okf/` is already excluded from `Workspace.load()`, indexes and search.

```sql
CREATE TABLE IF NOT EXISTS calls (
  id          INTEGER PRIMARY KEY,
  ts          TEXT NOT NULL,     -- UTC ISO-8601, ms precision
  source      TEXT NOT NULL,     -- 'mcp' | 'rest'
  tool        TEXT NOT NULL,     -- MCP tool name, or REST route id e.g. 'GET /concepts/{id}'
  client      TEXT,              -- MCP clientInfo "name/version"; REST: null
  run_id      TEXT,              -- one uuid per okf-mcp / okf-backend process
  ok          INTEGER NOT NULL,  -- 1/0
  status      INTEGER,           -- REST HTTP status; MCP null
  error       TEXT,              -- "ExcType: message" (truncated) when not ok
  duration_ms REAL NOT NULL,
  args        TEXT NOT NULL,     -- JSON, summarized
  result      TEXT               -- JSON, summarized; null on error
);
CREATE INDEX IF NOT EXISTS calls_ts   ON calls(ts);
CREATE INDEX IF NOT EXISTS calls_tool ON calls(tool);
PRAGMA user_version = 1;
```

`run_id` approximates a session for stdio MCP (Claude Code starts one
`okf-mcp` per session). Open with WAL mode and a short busy timeout (e.g.
2 s) since several servers can write one workspace's db concurrently.

### Module `okf_backend.audit`

- `audit_db_path(workspace) -> Path | None`.
- `record(workspace, *, source, tool, args, result=None, error=None, status=None,
  duration_ms, client=None)` — summarizes, inserts, swallows every exception
  (logged once per process via `logging` to stderr at warning level).
- `summarize_args(tool, args)` / `summarize_result(tool, result)` — level-2
  rules:
  - Strings longer than 200 chars → first 200 chars + `…(+N chars)`. Applies to
    `body`, `description`, frontmatter values, and anything else.
  - `frontmatter` keeps keys; values truncated as above.
  - Results per tool:
    - `search`: `{"count": n, "hits": [{"path", "score"}...]}` (no excerpts).
    - `get`: `{"concept_id", "type", "body_chars"}`.
    - `list` / `read_index` / `tree` / `dirs`: `{"count": n}` plus the first 20
      ids/paths.
    - write tools: the operation's result minus large fields (it is already
      small: ids, index paths, log keys).
    - unknown/other: generic truncation of the whole value to ~1 KB JSON.
- `audited(source, tool)` helpers / a context manager that times a call and
  calls `record` — shared by both adapters.
- `enabled()` — `BackendSettings.audit` (env `OKF_AUDIT`, default on; `0`/
  `false` disables).

### MCP integration (`okf_mcp/server.py`)

A decorator applied under `@mcp.tool()` to every tool (it must preserve the
signature FastMCP introspects, via `functools.wraps`). It resolves the
workspace the same way the tool does; if resolution itself fails, the failure
is recorded only when a workspace name is known and exists (otherwise there is
no db to write to). Captures arguments by name (excluding `ctx`), result or
exception (re-raised unchanged), duration, and `clientInfo` from
`ctx.session.client_params` when available. Writing happens in
`asyncio.to_thread` so the event loop is not blocked.

### REST integration (`okf_backend/api.py`)

Inside `handler()` for the per-workspace routes (not a generic middleware, so
the route template and parsed body are at hand): the route id is
`"<METHOD> <path template without prefix>"`, args are path params + query
params + JSON body, status is the response status, error is the error message
returned. Recorded for every outcome, including 403 read-only and 404. Portal
polling will produce many read rows; that is accepted (they can be filtered
by `source='rest'`).

### CLI `okf-audit` (script in okf-backend)

```
okf-audit --workspace NAME tail   [-n 50] [--tool T] [--source mcp|rest] [--errors]
okf-audit --workspace NAME stats  [--since 7d]   # per tool: calls, error %, p50/p95 ms
okf-audit --workspace NAME searches [--since 7d] [--zero-hits] [--below 0.3]
okf-audit --workspace NAME export [--since 7d] > calls.jsonl
okf-audit --workspace NAME prune  --older-than 90d
```

No automatic pruning in v1; `prune` is manual.

### Docs

`CLAUDE.md` + `docs/TECHNICAL.md`: mention `.okf/audit.db`, `OKF_AUDIT`, and
`okf-audit`. `okf-migrate-v2` leaves `audit.db` alone.

## Builder's calls (made by Claude, correctable)

- SQLite instead of JSON lines (reason above).
- 200-char truncation, 20-item list samples, ~1 KB generic cap.
- On by default; `OKF_AUDIT=0` disables.
- `run_id` per process as the session proxy; MCP `clientInfo` recorded.
- Registry-level routes and okf-claude hook reads not audited.
- No retention policy beyond manual `prune`.

## Left open

- **Claude session linking.** okf-claude could pass the session id to the
  server it registers, but stdio servers are started before SessionStart and
  Claude Code does not hand the session id to MCP servers, so it needs a
  separate investigation. `run_id` covers most of the need meanwhile.
- A portal "History" page reading the same db.

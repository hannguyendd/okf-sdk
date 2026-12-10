# OKF Audit Trail Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record every MCP tool call and per-workspace REST request (reads and failures included) in `<workspace>/.okf/audit.db`, and read it back with an `okf-audit` CLI.

**Architecture:** A new `okf_backend.audit` module owns the schema, level-2 summarizing and the never-failing `record()`. `okf_mcp.server` wraps every tool with an `audited` decorator; `okf_backend.api.handler()` records each per-workspace request. `okf_backend.audit_cli` provides `okf-audit`.

**Tech Stack:** Python 3.12, stdlib `sqlite3`, FastMCP (`mcp`), Starlette, pydantic-settings, pytest.

**Spec:** `docs/superpowers/specs/2026-12-10-okf-audit-trail-design.md`

## Global Constraints

- DB path: `<workspace.path>/.okf/audit.db`; skip silently when `workspace.path is None`.
- Schema exactly as the spec's `calls` table, `PRAGMA user_version = 1`, WAL, busy timeout 2000 ms.
- `source` ∈ `'mcp' | 'rest'`. REST `tool` = `"<METHOD> <route template without /api/workspaces/{workspace}>"`, e.g. `"GET /concepts/{concept_id:path}"`.
- Truncation: strings > 200 chars → first 200 + `"…(+N chars)"`; list samples 20 items; generic fallback cap 1024 chars of JSON.
- `OKF_AUDIT` (BackendSettings field `audit: bool = True`) disables recording when false.
- `record()` never raises; a failure logs one warning per process via `logging.getLogger("okf_backend.audit")`.
- Tests use `tmp_path` registries / `OKF_HOME`; never the real home. `okf-core` is not touched.

## Review Focus

- Two processes writing the same `audit.db` at once → both rows land (WAL + busy timeout). Test in Task 1.
- `.okf/audit.db` unwritable / corrupt → the tool call still returns its normal result. Tests in Task 1 (record) and Task 2 (MCP).
- Frontmatter holding non-JSON values (dates from YAML, sets) → args stored with `default=str`, no crash. Test in Task 1.
- FastMCP tool schemas unchanged by the decorator (no `ctx`, same params) → existing `test_tool_set` still passes; Task 2 adds a param-equality check.
- Unknown workspace / missing header → no db, no crash, original error re-raised unchanged. Tests in Tasks 2 and 3.

---

### Task 1: `okf_backend.audit` core

**Files:**
- Create: `packages/okf-backend/src/okf_backend/audit.py`
- Modify: `packages/okf-backend/src/okf_backend/settings.py` (add `audit: bool = True`)
- Test: `packages/okf-backend/tests/test_audit.py`

**Interfaces:**
- Produces:
  - `RUN_ID: str` (uuid4 hex, set at import)
  - `audit_db_path(workspace: Workspace) -> Path | None`
  - `connect(path: Path) -> sqlite3.Connection` (creates schema, WAL, timeout)
  - `truncate(value: Any) -> Any` (recursive: str/dict/list)
  - `summarize_args(tool: str, args: dict) -> dict`
  - `summarize_result(tool: str, result: Any) -> Any`
  - `record(workspace: Workspace | None, *, source: str, tool: str, args: dict, duration_ms: float, result: Any = None, error: BaseException | str | None = None, status: int | None = None, client: str | None = None) -> None`
  - `class Timer` context manager exposing `.ms` after exit (use `time.perf_counter`).
- Result summary keys by tool name (MCP name; REST maps its route to the same base name via `tool_base(tool)`):
  - `tool_base(tool: str) -> str`: `"search"`, `"get"`, `"list"`, `"read_index"`, `"tree"`, `"dirs"` for the matching REST routes (`GET /search`, `GET /concepts/{concept_id:path}`, `GET /concepts`, `GET /index`, `GET /tree`, `GET /dirs`), else the tool string unchanged.
  - `search` → `{"count", "hits": [{"path", "score"}]}`; `get` → `{"concept_id", "type", "body_chars"}`; `list`/`read_index`/`tree`/`dirs` → `{"count", "sample": first 20 ids/paths}`; else `truncate()` then 1024-char JSON cap (`{"truncated": "<first 1024 chars>"}` when over).
  - Results wrapped by MCP `_echo` (`{"workspace", "items"}` / `{"workspace", "hits"}`) must be unwrapped first.

- [ ] **Step 1: Write failing tests** in `test_audit.py` (fixture: `WorkspaceRegistry(tmp_path/"workspaces").create("w")`):
  - `test_record_creates_db_and_row`: `record(ws, source="mcp", tool="get", args={"concept_id": "a"}, duration_ms=1.5, result={"concept_id": "a", "frontmatter": {"type": "note"}, "body": "xyz"})`; open `audit.db`, one row with `ok=1`, `run_id == RUN_ID`, `json.loads(result) == {"concept_id": "a", "type": "note", "body_chars": 3}`.
  - `test_record_error`: `error=ValueError("boom")` → `ok=0`, `error == "ValueError: boom"`, `result is None`.
  - `test_truncate_long_string`: `truncate("x"*250) == "x"*200 + "…(+50 chars)"`; nested in dict/list too.
  - `test_search_summary_drops_excerpts`: hits with excerpts → only path/score kept, `count` correct.
  - `test_list_summary_samples_20`: 30 items → `count == 30`, `len(sample) == 20`.
  - `test_non_json_args`: `args={"frontmatter": {"d": datetime.date(2026,1,1)}}` records without raising.
  - `test_record_swallows_errors`: make `.okf/audit.db` a directory → `record(...)` returns `None`, no exception.
  - `test_no_local_path_skips`: workspace stub with `path = None` → no exception, nothing written.
  - `test_concurrent_writers`: 2 `multiprocessing` processes × 50 `record()` calls → 100 rows.
  - `test_settings_audit_flag`: `OKF_AUDIT=0` → `BackendSettings(_env_file=None).audit is False`; default `True`.

- [ ] **Step 2: Run** `uv run pytest packages/okf-backend/tests/test_audit.py -v` — Expected: FAIL (`ModuleNotFoundError: okf_backend.audit`).

- [ ] **Step 3: Implement** `audit.py` per the Interfaces above and add the settings field. `record` builds the row, `json.dumps(..., default=str, ensure_ascii=False)`, opens a connection per call (`connect`), inserts, closes; whole body in `try/except Exception`. Error text `f"{type(e).__name__}: {e}"` truncated to 500 chars; a `str` error is stored as-is (truncated).

- [ ] **Step 4: Run** `uv run pytest packages/okf-backend/tests/test_audit.py -v` — Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "feat(okf-backend): audit module recording calls to .okf/audit.db"`

---

### Task 2: Audit every MCP tool

**Files:**
- Modify: `packages/okf-mcp/src/okf_mcp/server.py`
- Test: `packages/okf-mcp/tests/test_audit_mcp.py`

**Interfaces:**
- Consumes: `audit.record`, `audit.Timer`, `BackendSettings().audit`.
- Produces: `audited(fn)` decorator in `server.py`, applied directly under every `@mcp.tool(...)`.

- [ ] **Step 1: Write failing tests** (reuse the `home` fixture shape and `_ctx` helper from `test_server.py`; read rows from `home/"workspaces"/"w"/".okf"/"audit.db"`):
  - `test_tool_call_recorded`: `server.add(_ctx(H), "notes/a", {"type": "note"}, "x")` then `server.get(...)` → 2 rows, tools `["add", "get"]`, `source == "mcp"`, `json.loads(args)` of add has `concept_id`, `frontmatter`, `body` and no `ctx`.
  - `test_failure_recorded_and_reraised`: `server.get(_ctx(H), "missing")` raises the same exception type as before; row `ok == 0`.
  - `test_unknown_workspace_no_db`: header `nope` → `ValueError` as before; no `audit.db` anywhere under `home/"workspaces"`.
  - `test_audit_disabled`: `OKF_AUDIT=0` → call succeeds, no `audit.db`.
  - `test_audit_failure_does_not_break_call`: make `audit.db` a directory → `server.list_(_ctx(H))` returns normally.
  - `test_schema_unchanged`: for each tool, `inputSchema["properties"]` keys equal the wrapped function's parameters minus `ctx`.
  - `test_client_info_recorded`: ctx with `session.client_params.clientInfo = SimpleNamespace(name="claude-code", version="1.2")` → `client == "claude-code/1.2"`.

- [ ] **Step 2: Run** `uv run pytest packages/okf-mcp/tests/test_audit_mcp.py -v` — Expected: FAIL.

- [ ] **Step 3: Implement `audited(fn)`**: `functools.wraps`; bind args with `inspect.signature(fn).bind(ctx, *a, **kw)`, drop `ctx`; time with `Timer`; on exception record and re-raise. Workspace for the record: try `workspace(ctx)`, on any exception use `None` (so `record` skips). Client: `getattr` chain `ctx.session.client_params.clientInfo` → `"name/version"`, `None` on any failure. Tool name: `fn.__name__.rstrip("_")` (so `list_` → `list`, matching the registered MCP name). Run `record` with `await asyncio.to_thread(...)`. Skip entirely when `not BackendSettings().audit`.

- [ ] **Step 4: Run** `uv run pytest packages/okf-mcp -v` — Expected: PASS (including existing `test_server.py`).

- [ ] **Step 5: Commit** `git commit -m "feat(okf-mcp): audit every tool call"`

---

### Task 3: Audit per-workspace REST requests

**Files:**
- Modify: `packages/okf-backend/src/okf_backend/api.py` (`create_app`, `handler`, `workspace_routes.r`)
- Modify: `packages/okf-backend/src/okf_backend/server.py` (pass `audit=BackendSettings().audit` into `create_app`)
- Test: `packages/okf-backend/tests/test_audit_rest.py`

**Interfaces:**
- Consumes: `audit.record`, `audit.Timer`.
- Produces: `create_app(..., audit: bool = True)`; `handler(fn, *, write=False, status=200, route: str | None = None)` — `route` set only by `workspace_routes.r` to `f"{METHOD} {path}"` (one Route per method, as today).

- [ ] **Step 1: Write failing tests** (registry fixture as in `test_rest_workspaces.py`, `TestClient(create_app(registry=reg))`):
  - `test_read_recorded`: `GET /api/workspaces/work/concepts` → row `source == "rest"`, `tool == "GET /concepts"`, `status == 200`, `ok == 1`.
  - `test_write_recorded_with_body_args`: `POST /concepts` with a 300-char body → `json.loads(args)["body"]` ends with `"…(+100 chars)"`, `status == 201`.
  - `test_error_recorded`: `GET /concepts/missing` → `status == 404`, `ok == 0`, `error` contains `"not found"`.
  - `test_read_only_refusal_recorded`: `create_app(..., read_only=True)` POST → `status == 403`, `ok == 0`.
  - `test_query_params_in_args`: `GET /search?q=hello&paths=a&paths=b` (search disabled is fine — record whatever outcome) → args include `q == "hello"`, `paths == ["a", "b"]`.
  - `test_registry_routes_not_recorded`: `GET /api/info`, `GET /api/workspaces` → no `audit.db` created.
  - `test_unknown_workspace_no_crash`: `GET /api/workspaces/nope/concepts` → same status as before, no exception.
  - `test_audit_flag_off`: `create_app(..., audit=False)` → no `audit.db`.

- [ ] **Step 2: Run** `uv run pytest packages/okf-backend/tests/test_audit_rest.py -v` — Expected: FAIL.

- [ ] **Step 3: Implement**: in `endpoint`, when `route` and `audit`: time the whole try block, capture the final `JSONResponse` status and, for errors, the `{"error"}` message; args = `{**path_params minus "workspace", **query (multi-valued keys as lists), **body}`; resolve the workspace with `registry.get(name)` inside `try` (`None` on failure); call `audit.record` via `await asyncio.to_thread`. Build each response once, record, then return it.

- [ ] **Step 4: Run** `uv run pytest packages/okf-backend -v` — Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "feat(okf-backend): audit per-workspace REST requests"`

---

### Task 4: `okf-audit` CLI and docs

**Files:**
- Create: `packages/okf-backend/src/okf_backend/audit_cli.py`
- Modify: `packages/okf-backend/pyproject.toml` (`okf-audit = "okf_backend.audit_cli:main"`), then `uv sync`
- Modify: `CLAUDE.md`, `docs/TECHNICAL.md` (`.okf/audit.db`, `OKF_AUDIT`, `okf-audit`)
- Test: `packages/okf-backend/tests/test_audit_cli.py`

**Interfaces:**
- Consumes: `audit.audit_db_path`, `audit.connect`, `WorkspaceRegistry()` (honours `OKF_HOME`).
- Produces: `main(argv: list[str] | None = None) -> int`; subcommands below. `--since`/`--older-than` accept `<n>d` / `<n>h`.

```
okf-audit --workspace NAME tail     [-n 50] [--tool T] [--source mcp|rest] [--errors]
okf-audit --workspace NAME stats    [--since 7d]           # tool, calls, error %, p50 ms, p95 ms
okf-audit --workspace NAME searches [--since 7d] [--zero-hits] [--below 0.3]
okf-audit --workspace NAME export   [--since 7d]           # JSON lines on stdout
okf-audit --workspace NAME prune    --older-than 90d       # prints rows deleted
```

- [ ] **Step 1: Write failing tests** (`OKF_HOME=tmp_path`, create `w`, seed rows with `audit.record`; use `capsys`):
  - `test_tail_filters`: 3 rows (2 `get`, 1 failing `add`) → `tail --errors` prints only the `add` line; `tail --tool get -n 1` prints one line.
  - `test_stats`: rows with durations 10, 20, 30 for `get` → output row for `get` shows `3` calls and p50 `20`.
  - `test_searches_zero_hits_and_below`: one search with 0 hits, one with top score 0.2, one with 0.9 → `--zero-hits` lists the first only; `--below 0.3` lists the first two.
  - `test_export_jsonl`: each stdout line `json.loads` with keys = table columns.
  - `test_prune`: one row with `ts` set 100 days back (UPDATE directly) → `prune --older-than 90d` prints `1`, row gone.
  - `test_no_db_message`: workspace with no `audit.db` → exit code 0, prints `no audit records`.
  - `test_unknown_workspace`: exit code 2, message lists workspaces.

- [ ] **Step 2: Run** `uv run pytest packages/okf-backend/tests/test_audit_cli.py -v` — Expected: FAIL.

- [ ] **Step 3: Implement** with `argparse` subparsers; p50/p95 computed in Python from the selected durations (nearest-rank). `searches` reads `tool_base(tool) == "search"` rows and inspects `result.hits[*].score`. Then update docs.

- [ ] **Step 4: Run** `uv run pytest -q` (whole suite) and `uv run okf-audit --help` — Expected: all PASS; help lists the 5 subcommands.

- [ ] **Step 5: Commit** `git commit -m "feat(okf-backend): okf-audit CLI; docs"`

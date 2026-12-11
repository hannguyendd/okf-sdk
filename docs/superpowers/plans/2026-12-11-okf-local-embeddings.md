# OKF Built-in Local Embeddings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An opt-in `local` embedding provider that downloads and runs a fastembed (ONNX) model in-process, so semantic search needs no external server.

**Architecture:** `okf_backend.embeddings` gains a `LocalEmbeddingConfig` and an in-process embedder (model loaded once per process, cached, lock-guarded), plus two dispatch helpers (`embedder_for`, `model_key`) that `search_workspace` uses instead of hard-wiring the HTTP client. `BackendSettings` picks the config from `OKF_EMBEDDING_PROVIDER`. A small `okf-embed-download` CLI pre-fetches the model.

**Tech Stack:** Python 3.12, `fastembed` (optional extra), pydantic-settings, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-okf-local-embeddings-design.md`

## Global Constraints

- `fastembed` is only an optional extra: `okf-backend[local]` (and a forwarding `okf-mcp[local]`). Never imported at module load; core install unchanged.
- No PyTorch / `sentence-transformers`.
- `OKF_EMBEDDING_PROVIDER` = `http` (default) | `local`, case-insensitive.
- Local default model: `BAAI/bge-small-en-v1.5`. Default cache dir: `<OKF_HOME>/models`; override `OKF_EMBEDDING_CACHE_DIR`.
- With `local`, `OKF_EMBEDDING_URL` is ignored; with `http`, behaviour is exactly as today.
- Every local failure (missing extra, download, unknown model, load) surfaces as `EmbeddingError`.
- Tests never download a model: fake the `fastembed` module via `sys.modules`. Tests set `OKF_HOME`, never touch the real home.

## Review Focus

1. **Offline / download fails on first search** → `EmbeddingError` with the cause, no raw traceback type leaking (Task 1 test `test_load_failure_becomes_embedding_error`).
2. **Unknown model name** (fastembed raises `ValueError`) → `EmbeddingError` naming the model (same test, parametrized).
3. **Two concurrent first searches** (portal threads, `asyncio.to_thread`) → model constructed once (Task 1 `test_model_loaded_once_across_threads`).
4. **Switching provider with the same model name** (`http` "bge" → `local` "bge") → store must rebuild, not mix vectors: local store key is `local:<model>` (Task 1 `test_model_key_distinguishes_providers`).
5. **`OKF_EMBEDDING_PROVIDER=LOCAL` / stale `OKF_EMBEDDING_URL` left set** → still local, URL ignored (Task 2 `test_provider_is_case_insensitive_and_ignores_url`).

---

### Task 1: Local embedder and dispatch helpers

**Files:**
- Modify: `packages/okf-backend/src/okf_backend/embeddings.py`
- Modify: `packages/okf-backend/pyproject.toml`, `packages/okf-mcp/pyproject.toml`, `uv.lock`
- Test: `packages/okf-backend/tests/test_local_embeddings.py` (new)

**Interfaces:**
- Produces (all in `okf_backend.embeddings`):
  - `DEFAULT_LOCAL_MODEL = "BAAI/bge-small-en-v1.5"`
  - `@dataclass(frozen=True) class LocalEmbeddingConfig: model: str = DEFAULT_LOCAL_MODEL; cache_dir: str | None = None; batch_size: int = 32`
  - `AnyEmbeddingConfig = EmbeddingConfig | LocalEmbeddingConfig`
  - `embed_local(texts: list[str], config: LocalEmbeddingConfig) -> list[list[float]]` — L2-normalized, input order.
  - `load_local_model(config: LocalEmbeddingConfig)` — returns the cached fastembed `TextEmbedding`; raises `EmbeddingError`.
  - `embedder_for(config: AnyEmbeddingConfig) -> Callable[[list[str]], list[list[float]]]`
  - `model_key(config: AnyEmbeddingConfig) -> str` — `config.model` for HTTP, `f"local:{config.model}"` for local.
  - `_MODELS: dict[tuple[str, str | None], object]` module cache (tests reset it).

- [ ] **Step 1: Write the failing tests** in `test_local_embeddings.py`. A `fake_fastembed` fixture installs a fake module with `monkeypatch.setitem(sys.modules, "fastembed", mod)` whose `TextEmbedding(model_name, cache_dir=None)` records constructor calls and whose `.embed(texts, batch_size=...)` yields one vector per text (e.g. `[float(len(t)), 1.0]`); an autouse fixture does `monkeypatch.setattr(embeddings, "_MODELS", {})`.

```python
def test_embed_local_returns_normalized_vectors_in_order(fake_fastembed):
    out = embed_local(["a", "bbb"], LocalEmbeddingConfig())
    assert len(out) == 2
    assert all(math.isclose(math.hypot(*v), 1.0) for v in out)
    assert out[0] != out[1]

def test_passes_model_and_cache_dir(fake_fastembed, tmp_path):
    embed_local(["x"], LocalEmbeddingConfig(model="m", cache_dir=str(tmp_path)))
    assert fake_fastembed.calls == [{"model_name": "m", "cache_dir": str(tmp_path)}]

def test_model_loaded_once_per_process(fake_fastembed):
    cfg = LocalEmbeddingConfig()
    embed_local(["x"], cfg); embed_local(["y"], cfg)
    assert len(fake_fastembed.calls) == 1

def test_model_loaded_once_across_threads(fake_fastembed):
    # fake constructor sleeps 0.05s; 8 threads call embed_local concurrently
    ...
    assert len(fake_fastembed.calls) == 1

def test_missing_extra_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastembed", None)
    with pytest.raises(EmbeddingError, match=r"okf-backend\[local\]"):
        embed_local(["x"], LocalEmbeddingConfig())

@pytest.mark.parametrize("exc", [OSError("offline"), ValueError("unknown model")])
def test_load_failure_becomes_embedding_error(fake_fastembed, exc):
    fake_fastembed.raise_on_init = exc
    with pytest.raises(EmbeddingError, match="BAAI/bge-small-en-v1.5"):
        embed_local(["x"], LocalEmbeddingConfig())

def test_failed_load_is_not_cached(fake_fastembed):
    # first init raises, second succeeds → second call works

def test_embedder_for_dispatches(fake_fastembed):
    assert embedder_for(LocalEmbeddingConfig())(["x"])  # local path
    # HTTP path: embedder_for(EmbeddingConfig(url=..., model="m")) is callable; not invoked

def test_model_key_distinguishes_providers():
    assert model_key(EmbeddingConfig(url="u", model="bge")) == "bge"
    assert model_key(LocalEmbeddingConfig(model="bge")) == "local:bge"
```

- [ ] **Step 2: Run** `uv run pytest packages/okf-backend/tests/test_local_embeddings.py -v` — expect FAIL (ImportError on `LocalEmbeddingConfig`).

- [ ] **Step 3: Implement** in `embeddings.py`. `load_local_model`: double-checked lookup in `_MODELS` under a module `threading.Lock`; `from fastembed import TextEmbedding` inside the function — `ImportError` → `EmbeddingError("local embeddings need the optional extra: install okf-backend[local] (uv sync --all-packages --extra local)")`; any other `Exception` from the constructor → `EmbeddingError(f"could not load local embedding model {config.model!r}: {exc}")`. `embed_local` calls `model.embed(texts, batch_size=config.batch_size)`, converts each array with `list(map(float, v))`, wraps runtime exceptions in `EmbeddingError`, and applies the existing `_normalize`. Update the module docstring to mention both providers. Note: use `.embed` for both documents and queries (the `Embedder` seam is one function).

- [ ] **Step 4: Packaging.** `packages/okf-backend/pyproject.toml`: `[project.optional-dependencies] local = ["fastembed>=0.9"]`. `packages/okf-mcp/pyproject.toml`: `[project.optional-dependencies] local = ["okf-backend[local]"]`. Run `uv lock`. Then check the install command really works: `uv sync --all-packages --extra local && uv run python -c "import fastembed"` — expect no error. If uv rejects `--extra local` for members, find the working form and use it verbatim in the `ImportError` message and the docs (Task 3). Finally `uv sync` (plain) so the dev venv is back to default, and confirm `uv run python -c "import fastembed"` now fails — proving the extra is optional.

- [ ] **Step 5: Run** `uv run pytest packages/okf-backend -q` — expect all PASS.

- [ ] **Step 6: Commit**
```bash
git add packages/okf-backend packages/okf-mcp/pyproject.toml uv.lock
git commit -m "feat(okf-backend): in-process local embedding provider (fastembed, optional extra)"
```

### Task 2: Settings and search wiring

**Files:**
- Modify: `packages/okf-backend/src/okf_backend/settings.py`
- Modify: `packages/okf-backend/src/okf_backend/operations.py:584-625` (`search_workspace`)
- Modify: `packages/okf-backend/src/okf_backend/api.py` (type hint of `search_config` only), `packages/okf-mcp/src/okf_mcp/server.py` (search tool docstring)
- Test: `packages/okf-backend/tests/test_settings_env_files.py`, `packages/okf-backend/tests/test_operations.py`

**Interfaces:**
- Consumes: Task 1's `LocalEmbeddingConfig`, `DEFAULT_LOCAL_MODEL`, `AnyEmbeddingConfig`, `embedder_for`, `model_key`.
- Produces:
  - `BackendSettings.embedding_provider: Literal["http", "local"] = "http"` (a `field_validator(mode="before")` lowercases/strips strings)
  - `BackendSettings.embedding_cache_dir: Path | None = None`
  - `BackendSettings.embedding_config() -> AnyEmbeddingConfig | None` — local: `LocalEmbeddingConfig(model=embedding_model or DEFAULT_LOCAL_MODEL, cache_dir=str(embedding_cache_dir or okf_home() / "models"))`; http: unchanged.
  - `search_workspace(..., config: AnyEmbeddingConfig | None, ...)` — same signature otherwise.

- [ ] **Step 1: Write failing tests.** Add `"OKF_EMBEDDING_PROVIDER", "OKF_EMBEDDING_CACHE_DIR"` to `_KEYS` in `test_settings_env_files.py`, then:

```python
def test_local_provider_defaults(dirs):
    home, _ = dirs
    (home / ".env").write_text("OKF_EMBEDDING_PROVIDER=local\n")
    cfg = BackendSettings().embedding_config()
    assert cfg == LocalEmbeddingConfig(model="BAAI/bge-small-en-v1.5", cache_dir=str(home / "models"))

def test_local_provider_model_and_cache_dir_override(dirs, monkeypatch, tmp_path):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("OKF_EMBEDDING_MODEL", "intfloat/multilingual-e5-small")
    monkeypatch.setenv("OKF_EMBEDDING_CACHE_DIR", str(tmp_path / "c"))
    cfg = BackendSettings().embedding_config()
    assert (cfg.model, cfg.cache_dir) == ("intfloat/multilingual-e5-small", str(tmp_path / "c"))

def test_provider_is_case_insensitive_and_ignores_url(dirs, monkeypatch):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "LOCAL")
    monkeypatch.setenv("OKF_EMBEDDING_URL", "http://stale/v1")
    assert isinstance(BackendSettings().embedding_config(), LocalEmbeddingConfig)

def test_http_provider_unchanged_without_url(dirs):
    assert BackendSettings().embedding_config() is None

def test_unknown_provider_is_rejected(dirs, monkeypatch):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "ollama")
    with pytest.raises(ValueError):  # pydantic ValidationError
        BackendSettings()
```

In `test_operations.py` (next to existing search tests, which pass `embed=`):

```python
def test_search_uses_local_embedder_and_local_model_key(ws, monkeypatch, tmp_path):
    # monkeypatch okf_backend.operations.embedder_for to return a fake embedder
    # and record the config it got; run search_workspace(config=LocalEmbeddingConfig(model="bge"))
    # assert the fake was called and VectorStore meta "model" == "local:bge"

def test_search_unconfigured_message_mentions_local_provider(ws):
    with pytest.raises(ValueError, match="OKF_EMBEDDING_PROVIDER=local"):
        search_workspace(ws, "q", config=None)
```

- [ ] **Step 2: Run** `uv run pytest packages/okf-backend/tests/test_settings_env_files.py packages/okf-backend/tests/test_operations.py -v` — expect the new tests FAIL.

- [ ] **Step 3: Implement.** Settings as in Interfaces. In `search_workspace`: default embedder `embed or embedder_for(config)`, store sync with `model=model_key(config)`, and the unconfigured `ValueError` text becomes `"embedding is not configured: set OKF_EMBEDDING_PROVIDER=local, or OKF_EMBEDDING_URL and OKF_EMBEDDING_MODEL"`. Widen the `search_config` annotation in `api.py`. Update the okf-mcp `search` docstring's "Needs OKF_EMBEDDING_URL and OKF_EMBEDDING_MODEL" sentence to "Needs OKF_EMBEDDING_PROVIDER=local (built-in model) or OKF_EMBEDDING_URL and OKF_EMBEDDING_MODEL", noting the first local search may download the model.

- [ ] **Step 4: Run** `uv run pytest -q` — expect all PASS (full suite: okf-mcp and REST search tests must be unaffected).

- [ ] **Step 5: Commit**
```bash
git add packages/okf-backend packages/okf-mcp/src
git commit -m "feat(okf-backend): OKF_EMBEDDING_PROVIDER=local selects the built-in embedder"
```

### Task 3: Pre-download CLI and docs

**Files:**
- Create: `packages/okf-backend/src/okf_backend/embed_cli.py`
- Modify: `packages/okf-backend/pyproject.toml` (`[project.scripts] okf-embed-download = "okf_backend.embed_cli:main"`)
- Modify: `docs/TECHNICAL.md` (settings table ~line 75, search section ~line 178), `packages/okf-mcp/README.md` (~line 143), `packages/okf-claude/README.md` (~line 55), `packages/okf-backend/README.md`, `CLAUDE.md` (okf-backend paragraph)
- Test: `packages/okf-backend/tests/test_embed_cli.py` (new)

**Interfaces:**
- Consumes: `BackendSettings.embedding_config()`, `load_local_model`, `embed_local`, `LocalEmbeddingConfig`.
- Produces: `main(argv: list[str] | None = None) -> int` (also used as the script; `raise SystemExit(main())` under `__main__`).

- [ ] **Step 1: Write failing tests** (reuse a fake-fastembed fixture; consider moving it to `packages/okf-backend/tests/conftest.py` so Task 1 and 3 share it):

```python
def test_downloads_configured_model(fake_fastembed, okf_home, monkeypatch, capsys):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "local")
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "BAAI/bge-small-en-v1.5" in out and "dim 2" in out and str(okf_home / "models") in out

def test_model_flag_overrides_setting(fake_fastembed, okf_home, monkeypatch):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "local")
    assert main(["--model", "x/y"]) == 0
    assert fake_fastembed.calls[-1]["model_name"] == "x/y"

def test_refuses_when_provider_is_not_local(okf_home, capsys):
    assert main([]) == 2
    assert "OKF_EMBEDDING_PROVIDER=local" in capsys.readouterr().err

def test_reports_load_error(fake_fastembed, okf_home, monkeypatch, capsys):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "local")
    fake_fastembed.raise_on_init = OSError("offline")
    assert main([]) == 1
    assert "offline" in capsys.readouterr().err
```

(`okf_home` fixture: `tmp_path` with `OKF_HOME` set, `chdir` into `tmp_path`, and all `OKF_EMBEDDING_*` env vars removed.)

- [ ] **Step 2: Run** `uv run pytest packages/okf-backend/tests/test_embed_cli.py -v` — expect FAIL (no module).

- [ ] **Step 3: Implement `embed_cli.main`.** argparse `prog="okf-embed-download"`, optional `--model`. Not local provider → stderr message, return 2. Else build the config (`dataclasses.replace` for `--model`), embed `["ok"]`, print `model <name> ready (dim <n>) in <cache_dir>`, return 0; `EmbeddingError` → stderr, return 1. Add the script entry; `uv sync`.

- [ ] **Step 4: Docs.** Add `OKF_EMBEDDING_PROVIDER` and `OKF_EMBEDDING_CACHE_DIR` rows and the local default for `OKF_EMBEDDING_MODEL` to the settings tables; a short "Built-in model (no server)" section in TECHNICAL.md: install command from Task 1 Step 4, `OKF_EMBEDDING_PROVIDER=local`, `okf-embed-download`, and the trade-off that each `okf-mcp` process (one per workspace) loads its own copy (~100–500 MB RAM); English default, `intfloat/multilingual-e5-small` suggested for other languages. okf-claude README: example `--server-env OKF_EMBEDDING_PROVIDER=local`. CLAUDE.md okf-backend paragraph: one sentence on the local provider, the `[local]` extra and `okf-embed-download`.

- [ ] **Step 5: Run** `uv run pytest -q` — expect all PASS.

- [ ] **Step 6: Real-model smoke test (manual, needs network).** `uv sync --all-packages --extra local` (form from Task 1), then with a scratch home:
```bash
OKF_HOME=$(mktemp -d) OKF_EMBEDDING_PROVIDER=local uv run okf-embed-download
```
Expect `model BAAI/bge-small-en-v1.5 ready (dim 384) in .../models`. Then restore with plain `uv sync`.

- [ ] **Step 7: Commit**
```bash
git add packages/okf-backend docs/TECHNICAL.md packages/okf-mcp/README.md packages/okf-claude/README.md CLAUDE.md uv.lock
git commit -m "feat(okf-backend): okf-embed-download pre-fetches the local model; docs"
```

# OKF built-in local embeddings — design

Date: 2026-12-11 · Status: approved, implemented · Size: small change

## Intent

Semantic search today needs an external OpenAI-compatible embedding server
(Ollama, LM Studio, …). Users want okf-backend to download and run an embedding
model **in-process**, so search works without running any other program.

## Goals

- An opt-in provider that embeds in-process, downloading the model on first
  use and caching it locally.
- Works everywhere search already works: `okf-backend` REST, `okf-mcp`, portal.
- A way to pre-download the model so the first search isn't a long download.

## Non-goals / anti-goals

- Not the default: a plain install must not pull in onnxruntime/numpy or
  download anything. A user who never opts in sees no change.
- No PyTorch (`sentence-transformers`): too heavy for this.
- No GPU support, no model sharing across processes.
- The HTTP provider stays exactly as it is.

## Approaches

1. **`fastembed` (chosen).** ONNX runtime, no torch, ~130 MB default model,
   downloads from Hugging Face and caches. Light enough for an optional extra.
2. `sentence-transformers`: widest model choice, but pulls torch (>1 GB).
3. Raw `onnxruntime` + `tokenizers` written by hand: smallest dependency set,
   but we'd reimplement download, pooling and per-model quirks that fastembed
   already handles.

Opt-in vs default: the user chose **opt-in**.

## Design

- **Packaging.** New optional extra `okf-backend[local]` = `fastembed`
  (lazily imported; core code never imports it at module load). The plan
  should make it installable for the shared workspace venv that `okf-mcp`
  runs from (e.g. a matching `okf-mcp[local]` forwarding extra) and document
  the `uv sync` command.
- **Settings** (`BackendSettings`, same env > `./.env` > `<OKF_HOME>/.env`):
  - `OKF_EMBEDDING_PROVIDER` = `http` (default) | `local`.
  - With `local`: `OKF_EMBEDDING_LOCAL_MODEL` optional (`OKF_EMBEDDING_MODEL`
    is ignored — amended after review: a leftover server model name broke the
    switch), default
    `BAAI/bge-small-en-v1.5`; `OKF_EMBEDDING_URL` ignored.
    Model cache dir `OKF_EMBEDDING_CACHE_DIR`, default
    `<OKF_HOME>/models`.
  - With `http`: unchanged (url + model required, else search disabled).
- **Embedding seam.** `embeddings.py` grows a local embedder that loads the
  fastembed model once per process (cached by model name + cache dir) and
  returns L2-normalized vectors, same contract as `embed_texts`. The config
  carries the provider; `search_workspace` picks the embedder from it. The
  vector store already keys on model name and rebuilds when the model or
  dimension changes, so switching providers needs no migration.
- **Errors.** `provider=local` without fastembed installed → a clear
  `EmbeddingError` naming the extra to install; download/load failures →
  `EmbeddingError`. Same surfacing as today's unreachable-server errors.
- **Pre-download.** A CLI command (e.g. `okf-backend download-model`, or a
  small `okf-embed-download` script — builder's call) that loads the
  configured model into the cache and prints its name and dimension.
- **Docs.** `docs/TECHNICAL.md`, `packages/okf-mcp/README.md`,
  `packages/okf-claude/README.md` settings tables; CLAUDE.md line on
  okf-backend.
- **Tests.** No real download in the suite: fake the fastembed module/model.
  Cover provider selection, defaults, missing-extra error, normalization, and
  that search uses the local embedder. Optionally one test marked to skip
  unless fastembed is installed.

## Left to the builder

- Exact CLI name/shape for pre-download.
- Whether `EmbeddingConfig` gets a `provider` field or a sibling
  `LocalEmbeddingConfig` type.
- Threading guard around the per-process model cache.
- Known trade-off to note in docs: each `okf-mcp` process (one per workspace)
  loads its own copy of the model (~100–500 MB RAM).

# The boring page

> Okie: "You came here on purpose? Fine. Here's how the sausage is made."

This is the technical side of **OK, Fine Memory**. The fun version is the
[README](../README.md).

- [What's in the box](#whats-in-the-box)
- [Words we use](#words-we-use)
- [Run it](#run-it)
- [Connect an AI agent (MCP)](#connect-an-ai-agent-mcp)
- [Upgrading from the bundle era](#upgrading-from-the-bundle-era)
- [Search](#search)
- [Develop](#develop)
- [Where things live on disk](#where-things-live-on-disk)
- [Design docs](#design-docs)

---

## What's in the box

`okf-sdk` is a [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/)
of [Open Knowledge Format](../packages/okf-core/CONFORMANCE.md) (OKF) tooling.
The root `pyproject.toml` is a virtual workspace root; packages live under `packages/`.

| Package | What it is | Stack |
|---|---|---|
| [`okf-core`](../packages/okf-core/) | Library: read, index and validate OKF bundles (`OKFDocument`, `Bundle`, `regenerate_indexes`, `validate_bundle`), workspaces (`WorkspaceRegistry`, `Workspace`), `export_subtree`, and the `Storage` interface. | Python 3.12, PyYAML only |
| [`okf-backend`](../packages/okf-backend/) | Operations (add, patch, move, delete, describe, mkdir, reindex), semantic search (embeddings + sqlite-vec), settings (`OKF_EMBEDDING_*`), the REST API (Starlette, CLI `okf-backend`), the `okf-migrate-v2` migration, and the audit trail (`okf-audit`). | Starlette, `pydantic-settings`, sqlite-vec |
| [`okf-mcp`](../packages/okf-mcp/) | Thin MCP server for agents, one workspace per server: its tools call `okf_backend.operations` in-process (stdio or streamable-http). | `mcp` (FastMCP) |
| [`okf-web`](../packages/okf-web/) | The **Memory portal** (**OK, Fine Memory**): the notebook-doodle UI, consuming the okf-backend REST API and served by `okf-backend --static`. | Vite, React 19, wouter, TanStack Query, Tailwind v4, rough.js |
| [`okf-claude`](../packages/okf-claude/) | Claude Code integration: `setup`/`uninstall`, session hooks, slash commands. Uses okf-backend for operations and registers the okf-mcp server. | Python 3.12 |

`okf-web` is bun-only (no `pyproject.toml`), so the uv workspace excludes it.

## Words we use

| Word | Means |
|---|---|
| **Workspace** | A named folder under `$OKF_HOME/workspaces/<name>`: one OKF bundle (the OKF spec's term for the on-disk unit) plus metadata in `.okf/workspace.json`. The portal shows each one as a notebook. |
| **Node** | A directory or a concept, addressed by a path relative to the workspace root. |
| **Concept** | One markdown file with YAML frontmatter (`type` is required). One unit of knowledge: a service, a decision, a recipe. |
| **`_index.md`** | The generated *directory listing* in every folder. Regenerated after each write. A directory's authored `description` lives in its frontmatter; the workspace's description is the root `_index.md`'s. |
| **`_log.md`** | An append-only change log per directory. |

There is nothing between a workspace and its nodes: top-level folders are
ordinary folders. The rules a valid bundle (a workspace) follows are in
[`packages/okf-core/CONFORMANCE.md`](../packages/okf-core/CONFORMANCE.md).

## Run it

Needs [uv](https://docs.astral.sh/uv/) and [Bun](https://bun.sh/).

```bash
uv sync                                   # Python side
cd packages/okf-web && bun install && bun run build && cd -
uv run okf-backend --static packages/okf-web/dist
# open http://127.0.0.1:8765
```

`okf-backend` options:

| Flag | Default | What it does |
|---|---|---|
| `--static DIR` | none (API only) | serve a built frontend (e.g. `packages/okf-web/dist`) |
| `--port PORT` | `8765` | port |
| `--host HOST` | `127.0.0.1` | bind address. **There is no auth**; keep it local. Only loopback names and this address are accepted as `Host`, and cross-site or non-JSON writes are refused (`0.0.0.0` turns the `Host` check off). |
| `--read-only` | off | disable every write endpoint |

Environment:

| Variable | Default | What it does |
|---|---|---|
| `OKF_HOME` | `~/.okf` | where workspaces live |
| `OKF_EMBEDDING_PROVIDER` | `http` | `local` runs a built-in model in-process (see [Search](#search)) |
| `OKF_EMBEDDING_URL` / `OKF_EMBEDDING_MODEL` | unset | an OpenAI-compatible embeddings server; enables search (both ignored with `local`) |
| `OKF_EMBEDDING_LOCAL_MODEL` | `BAAI/bge-small-en-v1.5` | the `local` provider's fastembed model |
| `OKF_EMBEDDING_CACHE_DIR` | `<OKF_HOME>/models` | where the `local` model is downloaded |
| `OKF_AUDIT` | on | `0`/`false` stops recording the audit trail |

`OKF_EMBEDDING_*` may also come from a dotenv file: `./.env` (the directory the
command starts in) beats `<OKF_HOME>/.env`, and a real environment variable
beats both. `OKF_HOME` itself is never read from a dotenv file.

Frontend development with hot reload:

```bash
uv run okf-backend                           # API on 8765
cd packages/okf-web && bun run dev      # UI on 5173, proxies /api to 8765
# OKF_API=http://127.0.0.1:9000 bun run dev   # point the proxy elsewhere
```

The landing page is a second Vite entry (`landing.html` → `src/landing/`).
In dev open `http://localhost:5173/landing.html`; `bun run build` writes
`dist/landing.html`, which `okf-backend --static` serves at `/landing.html`.

The landing page is also published to GitHub Pages
(https://hannguyendd.github.io/okf-sdk/) by `.github/workflows/landing-pages.yml`
on every push to `main` that touches `packages/okf-web`: it builds with
`--base=./` and ships `landing.html` as the site's `index.html`. One-time setup
(repo admin): Settings → Pages → Source: **GitHub Actions**.

Add `?intro` to the app URL to replay the opening animation (it plays once per tab,
and never under `prefers-reduced-motion`).

## Connect an AI agent (MCP)

Agents write into the same workspaces you browse. One MCP server serves one
workspace. With Claude Code:

```bash
claude mcp add okf-team --scope project \
  -- /path/to/okf-sdk/.venv/bin/okf-mcp --workspace team
```

Or in any MCP client config:

```json
{
  "mcpServers": {
    "okf-team": {
      "command": "/path/to/okf-sdk/.venv/bin/okf-mcp",
      "args": ["--workspace", "team"]
    }
  }
}
```

Over streamable-http (`okf-mcp --transport streamable-http`), the workspace is
the `X-OKF-Workspace` header, required on every request; `--workspace` is for
stdio only. There is no workspace argument on any tool and no prompt: an agent
that needs several workspaces gets several servers. The tools are `add`,
`patch`, `get`, `list`, `read_index`, `move`, `delete`, `reindex`, `describe`,
`mkdir` and `search(query, top_k, paths)`. Full details and the tool list:
[`packages/okf-mcp/README.md`](../packages/okf-mcp/README.md).

To hook Claude Code up in one go (server, session hooks, slash commands), use
`scripts/setup-claude-code.sh --workspace team` ([`okf-claude`](../packages/okf-claude/README.md)).

## Upgrading from the bundle era

Workspaces made before bundles were removed (`workspace.json` version 1) need a
one-time migration:

```bash
uv run okf-migrate-v2 --dry-run          # show what would change; write nothing
uv run okf-migrate-v2                    # migrate every workspace under $OKF_HOME
okf-claude setup --workspace <ws>        # re-run in each project that used okf-claude
```

It rewrites absolute links with the old bundle directory as a prefix, moves
bundle descriptions into `_index.md`, moves `okf_version` to the root
`_index.md`, writes `workspace.json` version 2 and drops `vectors.db` (rebuilt
on the next search). Running it again changes nothing.

Episodes written by okf-claude before the migration stay in `<old-bundle>/episodes/`
and are still shown at session start. New episodes go to `episodes/` at the
workspace root.

### Weekly episodes

Episodes are stored per ISO week (Monday–Sunday, UTC):
`episodes/2026-12-07_2026-12-13/2026-12-10-ab12cd34.md`. An episode's
`project` is the git repository root of the session's directory (worktrees map
to the main repo). Once a week is over, the SessionEnd job writes one summary per
project for it, `episodes/<week>/summary-<repo>-<hash6>.md` (type
`episode-week`), at most two per session end; a summary is rewritten when its
week's episodes change. SessionStart shows this week's raw episodes plus the
last few weekly summaries for the current project (`setup --weeks N`, default 4).

```bash
okf-claude migrate-episodes -w <ws> --dry-run     # move flat episodes/*.md into week folders
okf-claude summarize-weeks -w <ws> --all-projects # backfill weekly summaries now
```

## Search

Search is semantic: it embeds each folder's `_index.md` listing (which carries
the folder's description) through a local OpenAI-compatible embeddings server
or a built-in model, stored in the workspace's `.okf/vectors.db` (sqlite-vec) and
synced lazily at search time. Without `OKF_EMBEDDING_PROVIDER=local` or both
`OKF_EMBEDDING_URL` and `OKF_EMBEDDING_MODEL`, search is off and Okie naps on
the search page. The REST route is `GET /api/workspaces/{ws}/search?paths=`
(and the MCP tool takes `paths`: directory prefixes to limit the search).

### Built-in model (no server)

`OKF_EMBEDDING_PROVIDER=local` runs a [fastembed](https://github.com/qdrant/fastembed)
(ONNX, no PyTorch) model inside the backend / MCP server, so no Ollama or LM
Studio is needed. It is an optional extra:

```bash
uv sync --all-packages --extra local     # in this repo; elsewhere: okf-backend[local]
echo 'OKF_EMBEDDING_PROVIDER=local' >> ~/.okf/.env
uv run okf-embed-download                # fetch the model now (else: on the first search)
```

The default model is `BAAI/bge-small-en-v1.5` (English, 384 dimensions, ~130 MB);
for other languages try `OKF_EMBEDDING_LOCAL_MODEL=intfloat/multilingual-e5-small`.
`OKF_EMBEDDING_URL` and `OKF_EMBEDDING_MODEL` (a server's names) are ignored, so
an existing server setup can stay in place.
Models are cached in `OKF_EMBEDDING_CACHE_DIR` (default `<OKF_HOME>/models`).
These models read about 512 tokens, so text past ~2000 characters of an
`_index.md` is ignored; lower `OKF_EMBEDDING_MAX_CHARS` to match. Each process
loads its own copy (~100–500 MB of RAM): with one `okf-mcp` per workspace, that
is one copy per workspace. Switching provider or model rebuilds the vectors on
the next search. If a model was never downloaded and the network is down, the
first search fails after fastembed's retries (~40 s); further searches fail
fast for a minute before trying again. A plain `uv sync` removes the extra again.

## Audit trail

Every MCP tool call and every per-workspace REST request (reads and failures
included) is recorded in the workspace's `.okf/audit.db` (SQLite, table
`calls`): time, source (`mcp`/`rest`), tool or route, MCP client, a per-process
`run_id`, ok/status/error, duration, the arguments (strings cut to 200
characters) and a short result summary (search hit paths and scores, counts
and the first 20 ids for listings). Recording never fails a call; non-local
workspaces are not audited; `OKF_AUDIT=0` turns it off. Read it with
`okf-audit --workspace NAME`:

```
okf-audit --workspace team tail --errors          # recent failed calls
okf-audit --workspace team stats --since 7d       # per tool: calls, error %, p50/p95 ms
okf-audit --workspace team searches --zero-hits   # searches that found nothing
okf-audit --workspace team export > calls.jsonl
okf-audit --workspace team prune --older-than 90d
```

The portal shows it too: **History** in a workspace's header
(`#/w/<ws>/history`) lists the calls newest first, filterable by source and
failures. It reads `GET /api/workspaces/<ws>/history?limit=&before=&source=&errors=`
(newest first, `before` pages back past a call id), which is not itself recorded.

## Develop

```bash
uv sync                                  # shared .venv with every member + dev group
uv run pytest                            # all Python tests
uv run pytest packages/okf-core/tests/test_bundle.py -v

cd packages/okf-web
bun run test                             # Vitest + MSW (in-memory fake API)
bun run typecheck
bun run build
```

- All workspace file access goes through `okf_core.Storage` (`LocalStorage` by
  default, `MemoryStorage` in tests). Don't use `pathlib` on workspace files.
- Tests must set `OKF_HOME` or pass `root=`; never touch the real home folder.
- Add a Python package under `packages/<name>/` with its own `pyproject.toml`;
  the workspace members glob picks it up.
- Runtime deps: `uv add --package okf-core <pkg>`; dev deps: `uv add --dev <pkg>`.

### okf-web layout

```
packages/okf-web/
├── index.html, landing.html   two Vite entries (app, landing page)
├── src/
│   ├── pages/                 one file per route (wouter, hash routes)
│   ├── components/            Tree (explorer), Dialogs, Crumbs, Intro, ThemeToggle…
│   ├── doodle/                rough.js drawing primitives: Sketch, Btn, Mark, Okie…
│   ├── lib/                   api client, TanStack Query hooks, route scope, accent colour
│   ├── landing/               the landing page
│   ├── assets/                generated PNG doodles (Okie, icons, decor, landing art)
│   └── test/                  MSW fake backend + setup
└── brand/                     BRAND.md, brand board, logo files
```

Brand, voice and asset rules: [`packages/okf-web/brand/BRAND.md`](../packages/okf-web/brand/BRAND.md).
How the art is generated: [`packages/okf-web/ASSETS_PROMPT.md`](../packages/okf-web/ASSETS_PROMPT.md).

## Where things live on disk

```
~/.okf/workspaces/
└── team/                        a workspace (one OKF bundle)
    ├── .okf/
    │   ├── workspace.json       {"version": 2, "color"?}: the crayon colour
    │   ├── vectors.db           search index
    │   └── audit.db             audit trail of tool calls / requests
    ├── _index.md                generated listing (root; carries the workspace description)
    ├── _log.md                  change log
    ├── welcome.md               a concept
    ├── episodes/                e.g. Claude Code session episodes, one folder per week
    └── services/                an ordinary directory
        ├── _index.md
        └── payments-api.md
```

Everything is plain markdown. You can open it in any editor, commit it to git,
or grep it. Okie won't be offended. (Okie will be a little offended.)

## Design docs

- [Indexing library](superpowers/specs/2026-06-25-okf-core-indexing-library-design.md)
- [Conformance rules](superpowers/specs/2026-06-26-okf-conformance-rules-design.md)
- [MCP producer](superpowers/specs/2026-06-29-okf-mcp-producer-design.md)
- [Workspaces](superpowers/specs/2026-10-18-okf-core-workspace-design.md)
- [Storage interface](superpowers/specs/2026-10-19-okf-storage-interface-design.md)
- [Vector search](superpowers/specs/2026-10-19-okf-mcp-vector-search-design.md)
- [Web UI](superpowers/specs/2026-10-25-okf-web-ui-design.md)
- [Workspace targeting](superpowers/specs/2026-10-26-okf-workspace-targeting-design.md) (superseded)
- [Remove bundles and package split](superpowers/specs/2026-11-18-okf-remove-bundles-and-package-split-design.md)

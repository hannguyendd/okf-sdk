# okf-claude: weekly episode folders and per-project weekly summaries

Status: draft, 2026-12-10. Package: `packages/okf-claude`.

## Intent

Today every Claude Code session becomes one flat concept,
`episodes/<YYYY-MM-DD>-<session8>.md`, in a single episodes workspace that
serves all projects (repos are told apart by the `project: <cwd>` frontmatter).
SessionStart injects the newest `--recent` (default 5) episodes for the current
project.

The flat folder keeps growing, and five raw episodes is a short memory. This
change does two things:

1. **Weekly folders.** Episodes are stored in one folder per week, named by the
   week's start and end date.
2. **Weekly summaries, one per project per week.** Once a week is over, its
   episodes for a project are condensed into one summary concept. SessionStart
   loads this week's raw episodes plus the last few weekly summaries, so a
   session sees weeks of history for about the same context cost.

## Goals

- New episodes land in `episodes/<monday>_<sunday>/`.
- A finished week gets one summary per project that had sessions that week,
  written automatically with no scheduler setup.
- SessionStart shows, for the current project: raw episodes of weeks that
  have no summary yet (this week, and a just-ended week whose summary is still
  being written), plus the newest N weekly summaries.
- An `okf-claude summarize-weeks` command for manual backfill / re-runs.
- An `okf-claude migrate-episodes` command that moves existing flat episodes
  into week folders; until it runs, flat episodes keep working.

## Non-goals

- Deleting or pruning raw episodes. They are kept forever.
- Monthly or longer rollups.
- Cross-project summaries.
- A scheduler (cron/launchd) shipped by okf-claude.
- Changing the per-session episode summary prompt or format.

## Anti-goals (failure even if it "works")

- A SessionStart or SessionEnd hook that blocks or fails a session. All new
  work stays in the existing detached `episode` process; errors go to
  `<OKF_HOME>/logs/okf-claude.log`.
- One repo's work showing up in another repo's SessionStart context.
- Losing or duplicating an existing episode during migration or on resume.
- An unbounded burst of `claude -p` runs (e.g. right after migration, a year
  of backlog summarized in one session end).

## Constraints

- All file access through `okf_core.Storage`; writes through
  `okf_backend.operations` (`add_concept`, `patch_concept`, `move_concept`,
  `describe_directory`) so they reindex and log.
- Path segments must match `[A-Za-z0-9_][A-Za-z0-9_.\-]*`
  (`okf_core/paths.py`). Names starting with `_` are reserved for
  `_index.md` / `_log.md`, so summary files must not start with `_`.
- `add_concept` sets `timestamp` to write time; episodes already carry
  `started` (UTC ISO) and `session_id`.
- The summarizer is the same headless `claude -p` (tool-less,
  `OKF_CLAUDE_CHILD=1`, default model `haiku`) used for episodes.
- Hooks are configured by `okf-claude setup`; new hook arguments must be
  tolerated by old installs and vice versa (the CLI already ignores unknown
  hook arguments).

## Approaches considered

How the weekly summary gets triggered:

1. **In the SessionEnd `episode` job (chosen).** After writing the session's
   episode, the same detached job checks this project's finished weeks and
   summarizes any that need it. Zero setup; costs nothing when nothing is due.
   Lag: a week is summarized after the next session in that project ends.
2. **A detached job spawned from SessionStart.** Same check, sooner after the
   week ends, but the summary is never ready for the session that started it,
   and it adds a process to every session start. Rejected.
3. **A CLI command run by the user's cron/launchd.** Exact timing, but per-
   machine setup and silent when the machine is off. Rejected as the
   mechanism; **kept as the manual `summarize-weeks` command** (same function
   as 1).

The user picked 1 plus the command.

## Design

### Week and folder naming (decided)

- Weeks are ISO weeks, Monday–Sunday, computed in UTC (episode dates already
  are UTC).
- Folder: `episodes/<YYYY-MM-DD>_<YYYY-MM-DD>` — Monday `_` Sunday, e.g.
  `episodes/2026-12-07_2026-12-13`. Names sort chronologically.
- An episode's week is the week of its `started` time (falling back to now, as
  `episode_id` does today). Episode file names are unchanged:
  `episodes/2026-12-07_2026-12-13/2026-12-10-ab12cd34.md`.
- When a week folder is first created, set its `_index.md` description with
  `describe_directory`, e.g. `Claude Code sessions in 2026-W50 (Mon 7 Dec –
  Sun 13 Dec 2026), with one weekly summary per project.` Failure is cosmetic
  and ignored, like the `episodes/` description today.

### Episode writing changes

- `episode_id()` returns the week-folder path.
- **Normalize `project`.** Today it is the session's last `cwd`, so one repo
  splits into many "projects" (subfolders, `.claude/worktrees/...`, test
  dirs); a cleanup on 2026-12-10 found 17 such episodes. Record the git
  repository root of `cwd` instead (for a worktree, the main repo's root via
  `git rev-parse --git-common-dir`), falling back to `cwd` when not in a repo.
  SessionStart normalizes its `cwd` the same way before matching.
- **Resume of a legacy flat episode:** before creating, check the old flat id
  `episodes/<date>-<session8>`; if it exists, patch it in place (do not create
  a second copy in the week folder). Same for the pre-workspace legacy
  location `<dir>/episodes/` only if `recent_episodes` already reads it — not
  required otherwise.

### Weekly summary concept (decided: per project per week)

Summaries live only in the episodes workspace (`--episodes`, default the
first `--workspace`), beside the episodes they summarize.

- Id: `episodes/<week>/summary-<slug>`, where `<slug>` is the project folder's
  basename, sanitized to the allowed segment characters, plus `-` and the
  first 6 hex chars of `sha1(project path)`. Example:
  `summary-okf-sdk-3f9a1c`. The hash prevents collisions between two repos
  with the same folder name; matching is always by the `project`
  frontmatter, never by parsing the file name.
- Frontmatter:
  - `type: episode-week`
  - `title`, `description`, `tags` (from the summarizer)
  - `project`: full cwd path, same value as the episodes'
  - `week`: ISO week, e.g. `2026-W50`; `week_start`, `week_end` (dates)
  - `episodes`: list of the episode ids summarized
  - `source_timestamp`: the newest `timestamp` among those episodes
- Because its `type` is not `episode`, existing episode scanning ignores it.
- Body sections (prompt in a new `prompts/week_summary.md`, input = the
  week's episodes for that project, oldest first, each with title,
  description, date and body): `## Themes`, `## Outcomes`, `## Decisions`,
  `## Still open` (threads not visibly closed by a later episode that week).
  Same rules as the episode prompt: factual, no secrets, body under ~400
  words. Exact wording is left to the builder.

### When a week needs a summary

For a given project and week folder, a summary is **due** when:

- the week has ended (its Sunday is before today in UTC), and
- the folder contains ≥1 `type: episode` concept with that `project`, and
- either no summary exists for that project, or the summary is **stale**: the
  set of episode ids differs from its `episodes` list, or some episode's
  `timestamp` is newer than its `source_timestamp` (e.g. an older session was
  resumed and patched).

A stale summary is rewritten in place with `patch_concept`.

Episodes without a `project` are never summarized.

### Trigger in the SessionEnd job

In `write_episode_from_transcript` (detached `okf-claude episode` process),
after the episode is written — and also when the session was too short to get
an episode (the due-week check is cheap) — and only when `cwd` is known:

- find due weeks for this project, oldest first;
- summarize at most **2** per run (call: bounds cost after a long absence or a
  migration; the rest catch up on later session ends or via the command);
- each week is its own try/except: a failure is logged and the next run
  retries it.

Concurrency: two session ends can race on the same week. Both may summarize;
the second write patches the first (same id). Accepted — wasted tokens, no
corruption. The builder may add a cheap cross-process guard if one is easy.

### `okf-claude summarize-weeks`

```
okf-claude summarize-weeks --workspace WS
    [--project PATH | --all-projects]   # default: current directory
    [--max N]                           # default: no limit
    [--force]                           # rewrite even if not stale
    [--dry-run]                         # list what would be summarized
    [--model haiku]
```

Same function as the hook path. Prints one line per week/project handled.
Exits non-zero only on argument / workspace errors.

### `okf-claude migrate-episodes`

```
okf-claude migrate-episodes --workspace WS [--dry-run]
```

Moves every flat `episodes/<date>-<session8>.md` (type `episode`) into its
week folder using `move_concept` (keeps `timestamp`, rewrites inbound links).
Week is taken from `started`, else from the date in the file name. Idempotent;
does not summarize (run `summarize-weeks` after, if wanted). Legacy
`<dir>/episodes/` folders from the bundle era are left alone (they keep being
read as today).

### SessionStart

For the current project (`cwd`) in the episodes workspace:

1. **Summaries:** the newest `--weeks` (default **4**, `0` disables) weekly
   summaries for the project, newest first.
2. **Raw episodes:** episodes from weeks that have no non-stale summary for
   the project — normally this week, plus last week while its summary is
   pending — newest first, capped at `--recent` (default 5, unchanged).
   Flat (unmigrated) and bundle-era legacy episodes count as raw episodes too
   until migrated, so nothing disappears.
3. **Fallback:** if the project has neither, keep today's behavior (recent
   episodes from any project). Summaries never fall back across projects.

Rendering: keep the existing "Recent sessions" section for raw episodes
(newest episode's body previewed as today) and add a "Past weeks" section
listing each summary as `` `id` (week_start–week_end) **title** — description``.
Body previews for summaries are left to the builder within the existing
`OVERVIEW_CHARS`-style budget.

`okf-claude setup` gains `--weeks N` (default 4), passed to the session-start
hook like `--recent`. The scan must cope with many week folders: list
`episodes/`, sort folder names descending, and stop reading once enough
summaries and raw episodes are found (no full-tree read per session start).

`session_start.md` guidance changes from "`episodes/` ... do not write
episodes yourself" to mention that week folders and `summary-*` concepts are
also written automatically.

### Tests

Unit tests in `packages/okf-claude/tests` with `MemoryStorage` and an
injected summarizer (no `claude` binary, no real `OKF_HOME`): week math at
year boundaries (ISO week 53, Dec 31 / Jan 1), folder naming, resume of a flat
episode, due/stale detection, the per-run cap, project isolation in summaries
and SessionStart, migration idempotency and dry run, and old hook arguments
still accepted.

## Left to the builder

- Exact prompt wording and the summary body length limit.
- Module layout (e.g. a new `weeks.py` beside `episodes.py`).
- Slug sanitization details.
- How much of a summary's body SessionStart previews.
- Whether to add a cross-process guard against duplicate summarization.
- Docs: update `CLAUDE.md`'s okf-claude paragraph and `docs/TECHNICAL.md`.

## Calls made without explicit user input

- ISO Monday–Sunday weeks in UTC; `_` between the two dates.
- `summary-<basename>-<hash6>` naming, not `_summary` (underscore prefix is
  reserved).
- Summaries rewritten when stale; raw episodes never deleted.
- At most 2 summaries per session end.
- SessionStart defaults: 4 weekly summaries, 5 raw episodes; no cross-project
  fallback for summaries.
- Migration is an explicit command, not automatic.
- `project` is the git repo root (worktrees map to the main repo).
- The due-week check also runs after sessions too short to get an episode.

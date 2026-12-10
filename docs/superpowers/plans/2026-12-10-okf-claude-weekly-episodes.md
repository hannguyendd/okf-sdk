# Weekly episode folders and per-project weekly summaries — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store okf-claude episodes in `episodes/<monday>_<sunday>/` folders, write one summary per project per finished week, and show those summaries at SessionStart.

**Architecture:** Three new focused modules in `packages/okf-claude/src/okf_claude/`: `weeks.py` (week math and folder names), `projects.py` (git-root project key and slug), `summaries.py` (weekly summary detection, writing, and the SessionStart selection). `episodes.py` keeps episode writing/scanning and gains week folders; `hooks.py`, `cli.py`, `installer.py` wire it up. All writes go through `okf_backend.operations`.

**Tech Stack:** Python 3.12, `okf_core.Storage`, `okf_backend.operations`, pytest, headless `claude -p`.

**Spec:** `docs/superpowers/specs/2026-12-10-okf-claude-weekly-episodes-design.md`

## Global Constraints

- All workspace file access through `okf_core.Storage`; writes via `operations.add_concept` / `patch_concept` / `move_concept` / `describe_directory`.
- Path segments match `[A-Za-z0-9_][A-Za-z0-9_.\-]*`; summary files must not start with `_`.
- Weeks are ISO Monday–Sunday in UTC. Folder: `episodes/<YYYY-MM-DD>_<YYYY-MM-DD>`.
- Summary id: `episodes/<week>/summary-<slug>`; `<slug>` = sanitized basename + `-` + first 6 hex of `sha1(project)`. Matching is by `project` frontmatter only.
- Summary frontmatter: `type: episode-week`, `title`, `description`, `tags`, `project`, `week` (e.g. `2026-W50`), `week_start`, `week_end`, `episodes` (list of ids), `source_timestamp`.
- At most **2** summaries per SessionEnd run (`MAX_SUMMARIES_PER_RUN = 2`).
- SessionStart defaults: `--weeks 4` (0 disables), `--recent 5` (unchanged). Summaries never fall back across projects.
- Hooks never fail a session: new work runs inside the existing detached `episode` process; errors go to `episodes.log(...)`.
- Raw episodes are never deleted. Episodes with no `project` are never summarized.
- Tests use `MemoryStorage` or the `storage`/`okf_home` fixtures and injected summarizers; never the real `~/.okf` or the `claude` binary.
- Old hook command lines (without `--weeks`) must keep working.

## Review Focus

1. **Year boundary:** an episode started 2025-12-30 belongs to `episodes/2025-12-29_2026-01-04` with `week: 2026-W01` (Task 1 test).
2. **Sunday night UTC:** `started` 2026-12-13T23:30Z stays in `2026-12-07_2026-12-13`; a week is only "finished" once today (UTC) is after its Sunday (Tasks 1, 4 tests).
3. **`cwd` not a git repo, deleted, or git missing:** `project_root` returns the input unchanged and never raises (Task 1 test).
4. **One week's summarizer fails:** the next due week is still processed, nothing is written for the failed one, and it is due again next run (Task 4 test).
5. **Foreign things under `episodes/`:** a user folder like `episodes/notes/` or a malformed name is ignored by scanning, due detection, SessionStart and migration (Tasks 3, 6 tests).

---

### Task 1: Week math and project keys

**Files:**
- Create: `packages/okf-claude/src/okf_claude/weeks.py`
- Create: `packages/okf-claude/src/okf_claude/projects.py`
- Test: `packages/okf-claude/tests/test_weeks.py`, `packages/okf-claude/tests/test_projects.py`

**Interfaces:**
- Produces (`weeks.py`):
  - `week_bounds(d: date) -> tuple[date, date]` — Monday, Sunday.
  - `week_folder(when: datetime | date) -> str` — `"2026-12-07_2026-12-13"` (datetimes converted to UTC first).
  - `parse_week_folder(name: str) -> tuple[date, date] | None` — `None` unless name matches `^\d{4}-\d{2}-\d{2}_\d{4}-\d{2}-\d{2}$`, first is a Monday and second is first+6.
  - `iso_week(start: date) -> str` — `"2026-W50"`.
  - `week_description(start: date) -> str` — exactly `f"Claude Code sessions in {iso_week(start)} (Mon {s.day} {s:%b} – Sun {e.day} {e:%b %Y}), with one weekly summary per project."`
  - `is_finished(start: date, today: date) -> bool` — `today > start + 6 days`.
- Produces (`projects.py`):
  - `project_root(path: str) -> str` — main repo root; input unchanged on any failure.
  - `project_slug(project: str) -> str`.

- [ ] **Step 1: Write failing tests**

```python
def test_week_folder_year_boundary():
    assert weeks.week_folder(date(2025, 12, 30)) == "2025-12-29_2026-01-04"
    assert weeks.iso_week(date(2025, 12, 29)) == "2026-W01"

def test_week_folder_sunday_night_utc():
    assert weeks.week_folder(datetime(2026, 12, 13, 23, 30, tzinfo=timezone.utc)) == "2026-12-07_2026-12-13"
    # 2026-12-14T01:00+07:00 is Sunday 18:00 UTC
    assert weeks.week_folder(datetime(2026, 12, 14, 1, 0, tzinfo=timezone(timedelta(hours=7)))) == "2026-12-07_2026-12-13"

@pytest.mark.parametrize("name", ["notes", "2026-12-08_2026-12-14", "2026-12-07_2026-12-12", "2026-12-07-2026-12-13"])
def test_parse_week_folder_rejects(name):
    assert weeks.parse_week_folder(name) is None

def test_week_description_and_finished():
    assert weeks.week_description(date(2026, 12, 7)) == (
        "Claude Code sessions in 2026-W50 (Mon 7 Dec – Sun 13 Dec 2026), with one weekly summary per project.")
    assert not weeks.is_finished(date(2026, 12, 7), date(2026, 12, 13))
    assert weeks.is_finished(date(2026, 12, 7), date(2026, 12, 14))

def test_project_root_subdir_and_worktree(tmp_path):  # skip if git missing
    # git init repo; mkdir repo/sub; git worktree add repo/.claude/worktrees/x
    assert projects.project_root(str(repo / "sub")) == str(repo)
    assert projects.project_root(str(repo / ".claude/worktrees/x")) == str(repo)

def test_project_root_falls_back(tmp_path):
    assert projects.project_root(str(tmp_path / "missing")) == str(tmp_path / "missing")
    assert projects.project_root(str(tmp_path)) == str(tmp_path)  # not a repo

def test_project_slug():
    s = projects.project_slug("/Users/x/Programming/okf sdk!")
    assert re.fullmatch(r"okf-sdk-[0-9a-f]{6}", s)
    assert projects.project_slug("/a/app") != projects.project_slug("/b/app")
    assert re.fullmatch(r"project-[0-9a-f]{6}", projects.project_slug("/"))
```

(Resolve `repo` with `.resolve()` before comparing; macOS tmp paths go through `/private`.)

- [ ] **Step 2: Run** `uv run pytest packages/okf-claude/tests/test_weeks.py packages/okf-claude/tests/test_projects.py -v` — Expected: FAIL (modules missing).

- [ ] **Step 3: Implement `weeks.py` and `projects.py`.**
  - `project_root`: `git -C <path> rev-parse --path-format=absolute --git-common-dir` (timeout 5 s, `check=False`); if the result's basename is `.git`, return its parent; otherwise fall back to `git rev-parse --show-toplevel`; any exception or non-zero exit → return `path`. Return a resolved string.
  - `project_slug`: basename of the project, chars outside `[A-Za-z0-9_.-]` → `-`, runs of `-` collapsed, stripped of `-.`, empty → `"project"`; then `f"{base}-{sha1(project.encode()).hexdigest()[:6]}"`.

- [ ] **Step 4: Run the same command** — Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "feat(okf-claude): week math and git-root project keys"`

---

### Task 2: Write episodes into week folders

**Files:**
- Modify: `packages/okf-claude/src/okf_claude/episodes.py` (`episode_id`, `write_episode`)
- Modify: `packages/okf-claude/src/okf_claude/hooks.py` (`write_episode_from_transcript`: `project=projects.project_root(cwd) if cwd else None`)
- Test: `packages/okf-claude/tests/test_episodes.py`, `packages/okf-claude/tests/test_hooks.py` (update existing path assertions)

**Interfaces:**
- Consumes: `weeks.week_folder`, `weeks.parse_week_folder`, `weeks.week_description`, `projects.project_root`.
- Produces:
  - `episode_id(session_id, started) -> str` now `"episodes/<week>/<YYYY-MM-DD>-<short>"`.
  - `legacy_episode_id(session_id, started) -> str` — the old flat `"episodes/<YYYY-MM-DD>-<short>"`.
  - `ensure_week_dir(storage, folder: str) -> None` — sets `describe_directory(storage, f"episodes/{folder}", week_description(start))` if the folder's `_index.md` has no authored description; swallows `ValueError`.

- [ ] **Step 1: Update/add failing tests**

```python
def test_episode_id_uses_week_folder():
    started = datetime(2026, 11, 13, 23, 30, tzinfo=timezone.utc)
    assert episodes.episode_id("ab-cd-ef12-3456", started) == "episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12"

def test_write_episode_creates_week_folder_with_description(storage):
    r = episodes.write_episode(storage, Summary("T", "D", "b"), session_id="abcdef123", project="/p",
                               started=datetime(2026, 11, 13, tzinfo=timezone.utc))
    assert r["concept_id"] == "episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12"
    idx = OKFDocument.parse(storage.read_text("episodes/2026-11-09_2026-11-15/_index.md"))
    assert idx.frontmatter["description"].startswith("Claude Code sessions in 2026-W46")

def test_write_episode_resumes_legacy_flat_file_in_place(storage):
    # put a flat episodes/2026-11-13-abcdef12.md (type episode, session_id abcdef123)
    r = episodes.write_episode(storage, Summary("T2", "", "b2"), session_id="abcdef123", project="/p",
                               started=datetime(2026, 11, 13, tzinfo=timezone.utc))
    assert r["action"] == "updated" and r["concept_id"] == "episodes/2026-11-13-abcdef12"
    assert not storage.exists("episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12.md")
```

Also change `test_write_episode_creates_then_updates`, `test_episode_written_at_workspace_root`, `test_session_start_lists_recent_episodes`, `test_write_episode_from_transcript` to the week-folder ids (`2026-11-13` → folder `2026-11-09_2026-11-15`).

- [ ] **Step 2: Run** `uv run pytest packages/okf-claude/tests -v` — Expected: the new/updated tests FAIL.

- [ ] **Step 3: Implement.** In `write_episode`: if the legacy flat id exists, patch it and return; else if the week-folder id exists, patch; else add, then set the `episodes/` description (as today, first time) and `ensure_week_dir`. In `write_episode_from_transcript`, normalize `cwd` with `projects.project_root` before passing `project=`.

- [ ] **Step 4: Run** `uv run pytest packages/okf-claude -v` — Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "feat(okf-claude): write episodes into weekly folders under the git-root project"`

---

### Task 3: Read episodes across layouts

**Files:**
- Modify: `packages/okf-claude/src/okf_claude/episodes.py`
- Test: `packages/okf-claude/tests/test_episodes.py`

**Interfaces:**
- Consumes: `weeks.parse_week_folder`.
- Produces:
  - `week_dirs(storage) -> list[str]` — valid week folder names under `episodes/`, newest first.
  - `scan_dir(storage, directory: str, *, type_: str = EPISODE_TYPE) -> list[dict]` — renames `_scan_episode_dir`; items additionally carry `"frontmatter": dict`.
  - `flat_episodes(storage) -> list[dict]` — root `episodes/*.md` plus bundle-era `<dir>/episodes/` (today's sources).
  - `recent_episodes(storage, *, project=None, limit=5)` — unchanged signature; now also includes every week folder.

- [ ] **Step 1: Failing tests**

```python
def test_recent_episodes_reads_week_folders_and_flat(storage):
    _put_episode(storage, "episodes/2026-11-09_2026-11-15/2026-11-13-a.md", "Week", "2026-11-13T00:00:00Z")
    _put_episode(storage, "episodes/2026-11-05-b.md", "Flat", "2026-11-05T00:00:00Z")
    _put_episode(storage, "episodes/notes/x.md", "Ignored", "2026-11-20T00:00:00Z")
    assert [e["title"] for e in episodes.recent_episodes(storage, limit=10)] == ["Week", "Flat"]

def test_week_dirs_newest_first_and_ignores_others(storage):
    # create episodes/2026-11-02_2026-11-08, episodes/2026-11-09_2026-11-15, episodes/notes
    assert episodes.week_dirs(storage) == ["2026-11-09_2026-11-15", "2026-11-02_2026-11-08"]
```

- [ ] **Step 2: Run** `uv run pytest packages/okf-claude/tests/test_episodes.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the functions above; `recent_episodes` = `flat_episodes` + `scan_dir` of each week dir, then today's project filter/sort/limit.
- [ ] **Step 4: Run** `uv run pytest packages/okf-claude -v` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(okf-claude): read episodes from weekly folders"`

---

### Task 4: Weekly summaries

**Files:**
- Create: `packages/okf-claude/src/okf_claude/summaries.py`
- Create: `packages/okf-claude/src/okf_claude/prompts/week_summary.md`
- Modify: `packages/okf-claude/src/okf_claude/episodes.py` (extract `run_claude(prompt: str, *, model: str, claude_bin="claude", timeout=300) -> Summary` from `summarize_with_claude`, which keeps its signature and calls it)
- Test: `packages/okf-claude/tests/test_summaries.py`

**Interfaces:**
- Consumes: `episodes.week_dirs`, `episodes.scan_dir`, `episodes.ensure_week_dir`, `episodes.run_claude`, `episodes.Summary`, `episodes.log`, `weeks.*`, `projects.project_slug`.
- Produces:
  - `WEEK_TYPE = "episode-week"`, `MAX_SUMMARIES_PER_RUN = 2`.
  - `summary_id(folder: str, project: str) -> str`.
  - `week_summary(storage, folder, project) -> dict | None` — the summary item (same shape as `scan_dir`) whose `project` matches.
  - `is_stale(summary: dict | None, eps: list[dict]) -> bool` — `True` if no summary, the id set differs from `frontmatter["episodes"]`, or any episode `timestamp` > `frontmatter["source_timestamp"]`.
  - `due_weeks(storage, project, *, today: date) -> list[str]` — finished week folders with ≥1 episode of `project` whose summary is stale; oldest first.
  - `render_week(eps: list[dict]) -> str` — oldest first; per episode `### {title}` + date + description + body.
  - `write_week_summary(storage, folder, project, eps, summary: Summary) -> dict` — add or patch at `summary_id`, frontmatter per Global Constraints, then `ensure_week_dir`.
  - `summarize_due(storage, project, *, summarize: Callable[[str], Summary], today: date | None = None, limit: int | None = MAX_SUMMARIES_PER_RUN, force: bool = False, dry_run: bool = False) -> list[dict]` — each `{"week": folder, "project": project, "action": "created"|"updated"|"would-write"|"failed", "concept_id": str, "error"?: str}`. `force` treats every finished week with episodes as due. Each week in its own `try/except` → `failed` + `log(...)`.
  - `summarize_week_with_claude(text: str, *, model: str = "haiku") -> Summary` — fills `{{episodes}}` in `week_summary.md`.
  - `projects_in(storage) -> list[str]` — distinct non-empty `project` values over week folders.

- [ ] **Step 1: Failing tests** (helper `_ep(storage, folder, name, project, ts)` writes a `type: episode` file)

```python
TODAY = date(2026, 12, 10)

def test_due_weeks_only_finished_and_own_project(storage):
    _ep(storage, "2026-11-30_2026-12-06", "a", "/p", "2026-12-01T00:00:00Z")
    _ep(storage, "2026-11-30_2026-12-06", "b", "/q", "2026-12-01T00:00:00Z")
    _ep(storage, "2026-12-07_2026-12-13", "c", "/p", "2026-12-08T00:00:00Z")  # not finished
    assert summaries.due_weeks(storage, "/p", today=TODAY) == ["2026-11-30_2026-12-06"]

def test_summarize_due_writes_summary_with_frontmatter(storage):
    _ep(storage, "2026-11-30_2026-12-06", "a", "/p", "2026-12-01T00:00:00Z")
    seen = []
    r = summaries.summarize_due(storage, "/p", today=TODAY,
                                summarize=lambda t: seen.append(t) or Summary("W", "D", "## Themes\nx"))
    cid = summaries.summary_id("2026-11-30_2026-12-06", "/p")
    assert r == [{"week": "2026-11-30_2026-12-06", "project": "/p", "action": "created", "concept_id": cid}]
    fm = OKFDocument.parse(storage.read_text(cid + ".md")).frontmatter
    assert fm["type"] == "episode-week" and fm["project"] == "/p" and fm["week"] == "2026-W49"
    assert fm["week_start"] == "2026-11-30" and fm["week_end"] == "2026-12-06"
    assert fm["episodes"] == ["episodes/2026-11-30_2026-12-06/a"] and fm["source_timestamp"] == "2026-12-01T00:00:00Z"
    assert summaries.due_weeks(storage, "/p", today=TODAY) == []
    assert "### " in seen[0]

def test_stale_summary_is_rewritten(storage):
    # after a summary exists, add episode "b" to the same week → due again; summarize_due → action "updated"

def test_limit_and_oldest_first(storage):
    # three finished weeks with /p episodes → default call writes the two oldest; next call writes the third

def test_failed_week_does_not_block_next(storage):
    # two due weeks; summarize raises for the first → [failed, created]; first still due afterwards; log mentions it

def test_dry_run_writes_nothing(storage):
    # action "would-write"; no file

def test_summaries_ignored_as_episodes(storage):
    # after writing a summary, episodes.recent_episodes returns only episodes

def test_episode_without_project_never_summarized(storage):
    # episode file with no project → projects_in == [] and nothing due for ""
```

- [ ] **Step 2: Run** `uv run pytest packages/okf-claude/tests/test_summaries.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `summaries.py` and the prompt. The prompt mirrors `episode_summary.md`: answer one JSON object (`title`, `description`, `tags`, `body`); body sections `## Themes`, `## Outcomes`, `## Decisions`, `## Still open` (threads not closed by a later episode that week); factual, no secrets, body under 400 words; input in `<episodes>{{episodes}}</episodes>`.
- [ ] **Step 4: Run** `uv run pytest packages/okf-claude -v` — Expected: PASS (including the unchanged `test_summarize_with_claude_builds_isolated_command`).
- [ ] **Step 5: Commit** `git commit -m "feat(okf-claude): per-project weekly episode summaries"`

---

### Task 5: Summarize due weeks from the SessionEnd job

**Files:**
- Modify: `packages/okf-claude/src/okf_claude/hooks.py` (`write_episode_from_transcript`)
- Test: `packages/okf-claude/tests/test_hooks.py`

**Interfaces:**
- Consumes: `summaries.summarize_due`, `summaries.summarize_week_with_claude`, `projects.project_root`.
- Produces: `write_episode_from_transcript(..., summarize_week: Callable[[str], Summary] | None = None, today: date | None = None)` — after the episode step (written **or skipped as too short**), if `cwd` is set, calls `summarize_due(storage, project_root(cwd), summarize=summarize_week or (lambda t: summarize_week_with_claude(t, model=model)), today=today)` inside its own `try/except` that only logs. Return value unchanged.

- [ ] **Step 1: Failing tests**

```python
def test_episode_job_summarizes_due_week(storage, transcript_file):
    # seed a /p episode in 2026-11-02_2026-11-08
    weekly = []
    hooks.write_episode_from_transcript("team", transcript_path=str(transcript_file), session_id="deadbeef99",
        cwd="/p", summarize=lambda t: Summary("S", "", "b"),
        summarize_week=lambda t: weekly.append(t) or Summary("W", "", "w"), today=date(2026, 12, 10))
    assert storage.exists(summaries.summary_id("2026-11-02_2026-11-08", "/p") + ".md")

def test_short_session_still_summarizes_due_week(storage, tmp_path):
    # one-prompt transcript → returns None, but the due week gets its summary

def test_week_summary_failure_does_not_fail_episode(storage, transcript_file):
    # summarize_week raises → episode still written, return value is the episode result, log has the error
```

- [ ] **Step 2: Run** `uv run pytest packages/okf-claude/tests/test_hooks.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** as in Interfaces; resolve `storage` once and reuse it for both steps.
- [ ] **Step 4: Run** `uv run pytest packages/okf-claude -v` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(okf-claude): summarize finished weeks after each session"`

---

### Task 6: SessionStart shows weekly summaries

**Files:**
- Modify: `packages/okf-claude/src/okf_claude/summaries.py` (add `session_memory`)
- Modify: `packages/okf-claude/src/okf_claude/hooks.py` (`session_start`, `build_context`, new `_weeks_text`)
- Modify: `packages/okf-claude/src/okf_claude/prompts/session_start.md` (episodes guidance line)
- Modify: `packages/okf-claude/src/okf_claude/cli.py` (`hook session-start --weeks`, `setup --weeks`)
- Modify: `packages/okf-claude/src/okf_claude/installer.py` (`InstallConfig.weeks: int = 4`; `hook_command` appends `--weeks N` after `--recent`)
- Test: `packages/okf-claude/tests/test_summaries.py`, `test_hooks.py`, `test_installer.py`, `test_cli.py`

**Interfaces:**
- Produces:
  - `session_memory(storage, *, project: str | None, recent: int = 5, weeks: int = 4) -> tuple[list[dict], list[dict]]` — `(raw_episodes, week_summaries)`, both newest first.
    - summaries: up to `weeks` summaries for `project` (walk `week_dirs` newest first, stop once enough summaries and `recent` raw episodes are found).
    - raw: `project` episodes from week folders where `is_stale(week_summary(...), eps)`, plus `project` episodes from `flat_episodes`; newest first, capped at `recent`.
    - fallback: if both empty, `(recent_episodes(storage, project=project, limit=recent), [])` — today's behavior. `project=None` → that fallback directly.
  - `session_start(workspaces, *, episodes_workspace=None, recent=5, weeks=4, stdin=None, stdout=None)`; normalizes `event["cwd"]` with `project_root`.
  - `build_context(views, recent, episodes_workspace=None, weeks: list[dict] | None = None)`; `_weeks_text` renders `## Past weeks (newest first)` with lines `` - `{id}` ({week_start}–{week_end}) **{title}** — {description}``, then the newest summary's body truncated to `BODY_PREVIEW_CHARS` like the episode preview. Section is placed after "Recent sessions"; omitted when empty.
  - `session_start.md` line becomes: `` `episodes/` in {{episodes}} is written automatically when a session ends (weekly folders with one `summary-*` per project per week); do not write there yourself.``

- [ ] **Step 1: Failing tests**

```python
def test_session_memory_this_week_raw_plus_past_summaries(storage):
    # /p episodes in 3 finished weeks, all summarized; 1 episode this week; /q episode + summary last week
    raw, past = summaries.session_memory(storage, project="/p", recent=5, weeks=2)
    assert [e["id"] for e in raw] == ["episodes/2026-12-07_2026-12-13/now"]
    assert [s["frontmatter"]["week_start"] for s in past] == ["2026-11-30", "2026-11-23"]
    assert all(s["project"] == "/p" for s in past)

def test_session_memory_unsummarized_week_and_flat_count_as_raw(storage):
    # last week has /p episodes and no summary; a flat /p episode → all appear in raw, capped at recent

def test_session_memory_falls_back_without_project_history(storage):
    # only /q episodes → raw == recent_episodes(... project="/p") (i.e. /q ones), past == []

def test_session_memory_weeks_zero(storage):
    # weeks=0 → past == []

def test_session_start_renders_past_weeks(storage):
    _, out = _start({"cwd": "/p"}, weeks=4)
    ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "## Past weeks (newest first)" in ctx and "(2026-11-30–2026-12-06) **W**" in ctx

def test_session_start_cli_accepts_old_command_without_weeks(storage, capsys, monkeypatch):
    # cli.main(["hook", "session-start", "--workspace", "team", "--recent", "5"]) exits 0

def test_hook_command_includes_weeks():  # test_installer.py
    assert "--weeks 4" in installer.hook_command(InstallConfig(workspaces=["team"]), "SessionStart", okf_claude="okf-claude")
```

- [ ] **Step 2: Run** `uv run pytest packages/okf-claude -v` — Expected: new tests FAIL.
- [ ] **Step 3: Implement** per Interfaces; `session_start` replaces its `recent_episodes` call with `session_memory`.
- [ ] **Step 4: Run** `uv run pytest packages/okf-claude -v` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(okf-claude): load weekly summaries at session start (--weeks)"`

---

### Task 7: `okf-claude summarize-weeks` and `okf-claude migrate-episodes`

**Files:**
- Modify: `packages/okf-claude/src/okf_claude/summaries.py` (add `migrate_flat_episodes`)
- Modify: `packages/okf-claude/src/okf_claude/cli.py`
- Modify: `CLAUDE.md` (okf-claude paragraph), `docs/TECHNICAL.md` (episodes section ~lines 150–155 and the tree at ~215)
- Test: `packages/okf-claude/tests/test_summaries.py`, `packages/okf-claude/tests/test_cli.py`

**Interfaces:**
- Consumes: `summaries.summarize_due`, `summaries.projects_in`, `summaries.summarize_week_with_claude`, `projects.project_root`, `episodes.ensure_week_dir`, `operations.move_concept`.
- Produces:
  - `migrate_flat_episodes(storage, *, dry_run: bool = False) -> list[tuple[str, str]]` — `(old_id, new_id)` for each root-level `episodes/*.md` with `type: episode`; week from `started`, else the `YYYY-MM-DD` file-name prefix; files with neither are skipped and logged. Moves with `move_concept`, then `ensure_week_dir`. Bundle-era `<dir>/episodes/` untouched. Idempotent.
  - CLI `summarize-weeks --workspace WS [--project PATH | --all-projects] [--max N] [--force] [--dry-run] [--model haiku]`: project default `project_root(os.getcwd())`; `--project` also normalized; `--max` default `None` (no limit). Prints one line per result: `"{action} {concept_id}"` (+ `": {error}"`). Exit 1 only for argument/workspace errors.
  - CLI `migrate-episodes --workspace WS [--dry-run]`: prints `"{old} -> {new}"` per move (prefixed `would move ` on dry run), then a count line.

- [ ] **Step 1: Failing tests**

```python
def test_migrate_flat_episodes_moves_by_started_and_is_idempotent(storage):
    # flat episodes/2026-11-13-a.md with started 2026-11-13T09:00Z; flat 2026-11-05-b.md without started;
    # episodes/notes/x.md and a non-episode flat file stay put
    moved = summaries.migrate_flat_episodes(storage)
    assert ("episodes/2026-11-13-a", "episodes/2026-11-09_2026-11-15/2026-11-13-a") in moved
    assert ("episodes/2026-11-05-b", "episodes/2026-11-02_2026-11-08/2026-11-05-b") in moved
    assert summaries.migrate_flat_episodes(storage) == []
    # timestamps preserved: frontmatter["timestamp"] unchanged after move

def test_migrate_dry_run_moves_nothing(storage): ...

def test_cli_summarize_weeks_dry_run(storage, capsys, monkeypatch):
    # seed a due /p week; cli.main(["summarize-weeks", "-w", "team", "--project", "/p", "--dry-run"])
    assert "would-write episodes/2026-11-30_2026-12-06/summary-p-" in capsys.readouterr().out

def test_cli_summarize_weeks_unknown_workspace_exits_1(okf_home): ...

def test_cli_migrate_episodes(storage, capsys): ...
```

Patch `summaries.summarize_week_with_claude` in CLI tests so no `claude` process runs; pass a fixed `today` by patching the module's date source if needed (the plan leaves the mechanism to the implementer, e.g. a module-level `_today()` helper).

- [ ] **Step 2: Run** `uv run pytest packages/okf-claude -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `migrate_flat_episodes` and both subcommands; update `CLAUDE.md` and `docs/TECHNICAL.md` to describe week folders, `summary-*` concepts, `--weeks`, `summarize-weeks`, `migrate-episodes`, and the git-root `project`.
- [ ] **Step 4: Run** `uv run pytest -v` (whole workspace) — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(okf-claude): summarize-weeks and migrate-episodes commands; docs"`

---

## After the plan (manual, with the user)

Not part of the build: running `okf-claude migrate-episodes` and `summarize-weeks --all-projects` against the user's real `backend` and `yolo-agent` workspaces (backup already at `~/.okf/backups/episodes-2026-12-10/`), and re-running `okf-claude setup` in each project so hooks pass `--weeks`.

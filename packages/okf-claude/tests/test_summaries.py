from datetime import date

from okf_core import OKFDocument

from okf_claude import episodes, summaries
from okf_claude.episodes import Summary

TODAY = date(2026, 12, 10)
W49 = "2026-11-30_2026-12-06"


def _ep(storage, folder, name, project, ts, title=None):
    proj = f"project: {project}\n" if project else ""
    storage.write_text(
        f"episodes/{folder}/{name}.md",
        f"---\ntype: episode\ntitle: {title or name}\n{proj}timestamp: '{ts}'\n---\nbody of {name}\n",
    )


def _ok(title="W"):
    return lambda text: Summary(title, "D", "## Themes\nx", ["t"])


def test_due_weeks_only_finished_and_own_project(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    _ep(storage, W49, "b", "/q", "2026-12-01T00:00:00Z")
    _ep(storage, "2026-12-07_2026-12-13", "c", "/p", "2026-12-08T00:00:00Z")  # not finished
    storage.write_text("episodes/notes/x.md", "---\ntype: episode\nproject: /p\n---\nx\n")
    assert summaries.due_weeks(storage, "/p", today=TODAY) == [W49]


def test_summarize_due_writes_summary_with_frontmatter(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z", title="Alpha")
    seen = []
    r = summaries.summarize_due(storage, "/p", today=TODAY,
                                summarize=lambda t: seen.append(t) or Summary("W", "D", "## Themes\nx"))
    cid = summaries.summary_id(W49, "/p")
    assert cid.startswith(f"episodes/{W49}/summary-p-")
    assert r == [{"week": W49, "project": "/p", "action": "created", "concept_id": cid}]
    fm = OKFDocument.parse(storage.read_text(cid + ".md")).frontmatter
    assert fm["type"] == "episode-week" and fm["project"] == "/p" and fm["week"] == "2026-W49"
    assert fm["week_start"] == "2026-11-30" and fm["week_end"] == "2026-12-06"
    assert fm["episodes"] == [f"episodes/{W49}/a"] and fm["source_timestamp"] == "2026-12-01T00:00:00Z"
    assert summaries.due_weeks(storage, "/p", today=TODAY) == []
    assert "### Alpha" in seen[0] and "body of a" in seen[0]
    idx = OKFDocument.parse(storage.read_text(f"episodes/{W49}/_index.md"))
    assert idx.frontmatter["description"].startswith("Claude Code sessions in 2026-W49")


def test_stale_summary_is_rewritten(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok())
    _ep(storage, W49, "b", "/p", "2026-12-02T00:00:00Z")
    assert summaries.due_weeks(storage, "/p", today=TODAY) == [W49]
    [r] = summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok("W2"))
    assert r["action"] == "updated"
    fm = OKFDocument.parse(storage.read_text(r["concept_id"] + ".md")).frontmatter
    assert fm["title"] == "W2" and sorted(fm["episodes"]) == [f"episodes/{W49}/a", f"episodes/{W49}/b"]


def test_patched_episode_makes_summary_stale(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok())
    _ep(storage, W49, "a", "/p", "2026-12-09T00:00:00Z")  # resumed later
    assert summaries.due_weeks(storage, "/p", today=TODAY) == [W49]


def test_limit_and_oldest_first(storage):
    weeks3 = ["2026-11-16_2026-11-22", "2026-11-23_2026-11-29", W49]
    for w in weeks3:
        _ep(storage, w, "a", "/p", f"{w[:10]}T01:00:00Z")
    first = summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok())
    assert [r["week"] for r in first] == weeks3[:2]
    second = summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok())
    assert [r["week"] for r in second] == [W49]
    assert summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok()) == []


def test_failed_week_does_not_block_next(storage):
    _ep(storage, "2026-11-23_2026-11-29", "a", "/p", "2026-11-24T00:00:00Z", title="Bad")
    _ep(storage, W49, "b", "/p", "2026-12-01T00:00:00Z", title="Good")

    def summarize(text):
        if "### Bad" in text:
            raise RuntimeError("model down")
        return Summary("W", "", "x")

    r = summaries.summarize_due(storage, "/p", today=TODAY, summarize=summarize)
    assert [x["action"] for x in r] == ["failed", "created"] and "model down" in r[0]["error"]
    assert summaries.due_weeks(storage, "/p", today=TODAY) == ["2026-11-23_2026-11-29"]
    assert "model down" in episodes.log_path().read_text()


def test_dry_run_writes_nothing(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    [r] = summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok(), dry_run=True)
    assert r["action"] == "would-write" and not storage.exists(r["concept_id"] + ".md")


def test_force_rewrites_fresh_summary(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok())
    [r] = summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok("again"), force=True)
    assert r["action"] == "updated"


def test_summaries_ignored_as_episodes(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    summaries.summarize_due(storage, "/p", today=TODAY, summarize=_ok())
    assert [e["id"] for e in episodes.recent_episodes(storage, limit=10)] == [f"episodes/{W49}/a"]


def test_episode_without_project_never_summarized(storage):
    _ep(storage, W49, "a", None, "2026-12-01T00:00:00Z")
    _ep(storage, W49, "b", "/p", "2026-12-01T00:00:00Z")
    assert summaries.projects_in(storage) == ["/p"]
    assert summaries.summarize_due(storage, "", today=TODAY, summarize=_ok()) == []


def test_summarize_week_with_claude_fills_prompt(okf_home, monkeypatch):
    seen = {}

    class Proc:
        returncode = 0
        stdout = '{"title": "T", "body": "B"}'
        stderr = ""

    monkeypatch.setattr(episodes.subprocess, "run", lambda cmd, **kw: seen.update(cmd=cmd, **kw) or Proc())
    s = summaries.summarize_week_with_claude("EPISODES", model="sonnet")
    assert s.title == "T" and "EPISODES" in seen["input"] and "{{episodes}}" not in seen["input"]
    assert seen["env"][episodes.CHILD_ENV] == "1"


def _summarize_week(storage, folder, project):
    eps = summaries._project_episodes(storage, folder, project)
    summaries.write_week_summary(storage, folder, project, eps, Summary(f"S {folder[:10]}", "SD", "sum body"))


def test_session_memory_this_week_raw_plus_past_summaries(storage):
    for w in ["2026-11-16_2026-11-22", "2026-11-23_2026-11-29", W49]:
        _ep(storage, w, "a", "/p", f"{w[:10]}T01:00:00Z")
        _summarize_week(storage, w, "/p")
    _ep(storage, "2026-12-07_2026-12-13", "now", "/p", "2026-12-08T00:00:00Z")
    _ep(storage, W49, "q", "/q", "2026-12-01T00:00:00Z")
    _summarize_week(storage, W49, "/q")
    raw, past = summaries.session_memory(storage, project="/p", recent=5, weeks=2)
    assert [e["id"] for e in raw] == ["episodes/2026-12-07_2026-12-13/now"]
    assert [s["frontmatter"]["week_start"] for s in past] == ["2026-11-30", "2026-11-23"]
    assert all(s["project"] == "/p" for s in past)


def test_session_memory_unsummarized_week_and_flat_count_as_raw(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    _ep(storage, W49, "b", "/p", "2026-12-02T00:00:00Z")
    storage.write_text("episodes/2026-11-01-flat.md",
                       "---\ntype: episode\ntitle: flat\nproject: /p\ntimestamp: '2026-11-01T00:00:00Z'\n---\nx\n")
    raw, past = summaries.session_memory(storage, project="/p", recent=2, weeks=4)
    assert [e["title"] for e in raw] == ["b", "a"] and past == []
    raw, _ = summaries.session_memory(storage, project="/p", recent=5, weeks=4)
    assert [e["title"] for e in raw] == ["b", "a", "flat"]


def test_session_memory_stale_week_shows_raw_and_summary(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    _summarize_week(storage, W49, "/p")
    _ep(storage, W49, "b", "/p", "2026-12-02T00:00:00Z")
    raw, past = summaries.session_memory(storage, project="/p")
    assert [e["title"] for e in raw] == ["b", "a"] and len(past) == 1


def test_session_memory_falls_back_without_project_history(storage):
    _ep(storage, W49, "q", "/q", "2026-12-01T00:00:00Z")
    _summarize_week(storage, W49, "/q")
    raw, past = summaries.session_memory(storage, project="/p")
    assert [e["title"] for e in raw] == ["q"] and past == []
    raw, past = summaries.session_memory(storage, project=None)
    assert [e["title"] for e in raw] == ["q"] and past == []


def test_session_memory_weeks_zero_and_foreign_folders(storage):
    _ep(storage, W49, "a", "/p", "2026-12-01T00:00:00Z")
    _summarize_week(storage, W49, "/p")
    storage.write_text("episodes/notes/x.md", "---\ntype: episode-week\nproject: /p\n---\nx\n")
    raw, past = summaries.session_memory(storage, project="/p", weeks=0)
    assert past == [] and [e["title"] for e in raw] == ["a"]  # weeks=0: raw episodes as before
    raw, past = summaries.session_memory(storage, project="/p", weeks=4)
    assert [s["id"] for s in past] == [summaries.summary_id(W49, "/p")]


def _flat(storage, name, started=None, type_="episode"):
    st = f"started: '{started}'\n" if started else ""
    storage.write_text(
        f"episodes/{name}.md",
        f"---\ntype: {type_}\ntitle: {name}\nproject: /p\n{st}timestamp: '2026-11-20T00:00:00Z'\n---\nx\n",
    )


def test_migrate_flat_episodes_moves_by_started_and_is_idempotent(storage):
    _flat(storage, "2026-11-13-a", started="2026-11-16T01:00:00+07:00")  # Sunday 18:00 UTC
    _flat(storage, "2026-11-05-b")
    _flat(storage, "notes-c")  # no date anywhere → skipped
    _flat(storage, "2026-11-05-n", type_="note")
    storage.write_text("episodes/notes/x.md", "---\ntype: episode\n---\nx\n")
    moved = summaries.migrate_flat_episodes(storage)
    assert sorted(moved) == [
        ("episodes/2026-11-05-b", "episodes/2026-11-02_2026-11-08/2026-11-05-b"),
        ("episodes/2026-11-13-a", "episodes/2026-11-09_2026-11-15/2026-11-13-a"),
    ]
    doc = OKFDocument.parse(storage.read_text("episodes/2026-11-09_2026-11-15/2026-11-13-a.md"))
    assert doc.frontmatter["timestamp"] == "2026-11-20T00:00:00Z"
    idx = OKFDocument.parse(storage.read_text("episodes/2026-11-02_2026-11-08/_index.md"))
    assert idx.frontmatter["description"].startswith("Claude Code sessions in 2026-W45")
    assert storage.exists("episodes/notes-c.md") and storage.exists("episodes/2026-11-05-n.md")
    assert summaries.migrate_flat_episodes(storage) == []


def test_migrate_dry_run_moves_nothing(storage):
    _flat(storage, "2026-11-05-b")
    assert summaries.migrate_flat_episodes(storage, dry_run=True) == [
        ("episodes/2026-11-05-b", "episodes/2026-11-02_2026-11-08/2026-11-05-b")]
    assert storage.exists("episodes/2026-11-05-b.md")


def test_failing_oldest_weeks_do_not_starve_later_ones(storage):
    for w, title in [("2026-11-09_2026-11-15", "Bad1"), ("2026-11-16_2026-11-22", "Bad2"), (W49, "Good")]:
        _ep(storage, w, "a", "/p", f"{w[:10]}T01:00:00Z", title=title)

    def summarize(text):
        if "### Bad" in text:
            raise RuntimeError("too big")
        return Summary("W", "", "x")

    r = summaries.summarize_due(storage, "/p", today=TODAY, summarize=summarize)
    assert [x["action"] for x in r] == ["failed", "failed", "created"]
    assert storage.exists(summaries.summary_id(W49, "/p") + ".md")


def test_migrate_continues_past_a_failed_move(storage):
    _flat(storage, "2026-11-05-a")
    _flat(storage, "2026-11-06-b")
    storage.write_text("episodes/2026-11-02_2026-11-08/2026-11-05-a.md", "---\ntype: episode\n---\nx\n")
    failed = []
    moved = summaries.migrate_flat_episodes(storage, failed=failed)
    assert moved == [("episodes/2026-11-06-b", "episodes/2026-11-02_2026-11-08/2026-11-06-b")]
    assert [f[0] for f in failed] == ["episodes/2026-11-05-a"]

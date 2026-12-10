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

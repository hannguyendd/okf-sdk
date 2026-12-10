from datetime import datetime, timezone

import pytest
from okf_core import OKFDocument

from okf_claude import episodes
from okf_claude.episodes import Summary, SummaryError


def test_episode_id_uses_utc_day_and_short_session():
    started = datetime(2026, 11, 13, 23, 30, tzinfo=timezone.utc)
    assert episodes.episode_id("ab-cd-ef12-3456", started) == "episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12"


def test_parse_summary_tolerates_fences_and_prose():
    text = 'Here you go:\n```json\n{"title": "T", "description": "D", "tags": ["a", ""], "body": "B"}\n```'
    s = episodes.parse_summary(text)
    assert (s.title, s.description, s.tags, s.body) == ("T", "D", ["a"], "B")


@pytest.mark.parametrize("text", ["no json", '{"title": "", "body": "x"}', "{bad json}"])
def test_parse_summary_rejects_bad_output(text):
    with pytest.raises(SummaryError):
        episodes.parse_summary(text)


def test_write_episode_creates_then_updates(storage):
    started = datetime(2026, 11, 13, 9, tzinfo=timezone.utc)
    s = Summary("Delete tool", "Added delete", "## Goal\nx", ["mcp"])
    r1 = episodes.write_episode(storage, s, session_id="abcdef123", project="/p", started=started, reason="exit")
    assert r1["action"] == "created" and r1["concept_id"] == "episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12"
    doc = OKFDocument.parse(storage.read_text("episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12.md"))
    assert doc.frontmatter["type"] == "episode"
    assert doc.frontmatter["project"] == "/p"
    assert doc.frontmatter["session_id"] == "abcdef123"
    index = OKFDocument.parse(storage.read_text("episodes/_index.md"))
    assert index.frontmatter["description"] == episodes.EPISODE_DIR_DESCRIPTION

    s2 = Summary("Delete tool v2", "More", "## Goal\ny")
    r2 = episodes.write_episode(storage, s2, session_id="abcdef123", project="/p", started=started)
    assert r2["action"] == "updated"
    assert OKFDocument.parse(storage.read_text("episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12.md")).body.strip() == "## Goal\ny"


def test_recent_episodes_newest_first_and_prefers_project(storage):
    for i, (sid, project) in enumerate([("aaaa1111", "/p"), ("bbbb2222", "/q"), ("cccc3333", "/p")]):
        r = episodes.write_episode(storage, Summary(f"E{i}", "", "b"), session_id=sid, project=project,
                                   started=datetime(2026, 11, 10 + i, tzinfo=timezone.utc))
        key = r["concept_id"] + ".md"
        doc = OKFDocument.parse(storage.read_text(key))
        doc.frontmatter["timestamp"] = f"2026-11-{10 + i}T00:00:00Z"
        storage.write_text(key, doc.serialize())
    assert [e["title"] for e in episodes.recent_episodes(storage, project="/p")] == ["E2", "E0"]
    assert [e["title"] for e in episodes.recent_episodes(storage, project="/none")] == ["E2", "E1", "E0"]
    assert len(episodes.recent_episodes(storage, limit=1)) == 1
    assert episodes.recent_episodes(storage, limit=0) == []


def test_recent_episodes_empty_workspace(storage):
    assert episodes.recent_episodes(storage) == []


def test_summarize_with_claude_builds_isolated_command(okf_home, monkeypatch):
    seen = {}

    class Proc:
        returncode = 0
        stdout = '{"title": "T", "body": "B"}'
        stderr = ""

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return Proc()

    monkeypatch.setattr(episodes.subprocess, "run", fake_run)
    s = episodes.summarize_with_claude("TRANSCRIPT", model="sonnet")
    assert s.title == "T"
    assert seen["cmd"][:4] == ["claude", "-p", "--model", "sonnet"]
    assert "--strict-mcp-config" in seen["cmd"] and "--no-session-persistence" in seen["cmd"]
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == ""
    assert "TRANSCRIPT" in seen["input"] and "{{transcript}}" not in seen["input"]
    assert seen["env"][episodes.CHILD_ENV] == "1"


def test_episode_written_at_workspace_root(storage):
    r = episodes.write_episode(storage, Summary("T", "", "b"), session_id="abcdef123", project="/p",
                               started=datetime(2026, 11, 13, tzinfo=timezone.utc))
    ws_storage = episodes.workspace_storage("team")
    assert r["concept_id"] == "episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12"
    assert ws_storage.exists("episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12.md")


def _put_episode(storage, key, title, timestamp):
    storage.write_text(
        key,
        "---\ntype: episode\ntitle: %s\ntimestamp: '%s'\n---\nbody\n" % (title, timestamp),
    )


def test_recent_episodes_includes_pre_migration_dirs(storage):
    _put_episode(storage, "notes/episodes/2026-11-01-old1.md", "Old1", "2026-11-01T00:00:00Z")
    _put_episode(storage, "notes/episodes/2026-11-03-old2.md", "Old2", "2026-11-03T00:00:00Z")
    _put_episode(storage, "episodes/2026-11-05-new1.md", "New1", "2026-11-05T00:00:00Z")
    _put_episode(storage, "episodes/2026-11-02-new2.md", "New2", "2026-11-02T00:00:00Z")
    got = episodes.recent_episodes(storage, limit=10)
    assert [e["title"] for e in got] == ["New1", "Old2", "New2", "Old1"]
    assert got[1]["id"] == "notes/episodes/2026-11-03-old2"
    assert [e["title"] for e in episodes.recent_episodes(storage, limit=3)] == ["New1", "Old2", "New2"]


def test_recent_episodes_top_level_dir_without_episodes_is_fine(storage):
    storage.write_text("notes/a.md", "---\ntype: note\n---\nx")
    storage.write_text("_hidden/episodes/x.md", "---\ntype: episode\n---\nx")
    assert episodes.recent_episodes(storage) == []
    _put_episode(storage, "episodes/2026-11-05-new1.md", "New1", "2026-11-05T00:00:00Z")
    assert [e["title"] for e in episodes.recent_episodes(storage)] == ["New1"]


def test_recent_episodes_reads_week_folders_and_flat(storage):
    _put_episode(storage, "episodes/2026-11-09_2026-11-15/2026-11-13-a.md", "Week", "2026-11-13T00:00:00Z")
    _put_episode(storage, "episodes/2026-11-05-b.md", "Flat", "2026-11-05T00:00:00Z")
    _put_episode(storage, "episodes/notes/x.md", "Ignored", "2026-11-20T00:00:00Z")
    _put_episode(storage, "episodes/2026-11-10_2026-11-16/bad.md", "BadFolder", "2026-11-21T00:00:00Z")
    got = episodes.recent_episodes(storage, limit=10)
    assert [e["title"] for e in got] == ["Week", "Flat"]
    assert got[0]["id"] == "episodes/2026-11-09_2026-11-15/2026-11-13-a"


def test_week_dirs_newest_first_and_ignores_others(storage):
    for d in ["2026-11-02_2026-11-08", "2026-11-09_2026-11-15", "notes"]:
        storage.write_text(f"episodes/{d}/x.md", "---\ntype: episode\n---\nx")
    assert episodes.week_dirs(storage) == ["2026-11-09_2026-11-15", "2026-11-02_2026-11-08"]
    assert episodes.week_dirs(storage.child("nothing")) == []


def test_scan_dir_carries_frontmatter(storage):
    _put_episode(storage, "episodes/2026-11-09_2026-11-15/a.md", "A", "2026-11-13T00:00:00Z")
    [item] = episodes.scan_dir(storage, "episodes/2026-11-09_2026-11-15")
    assert item["frontmatter"]["title"] == "A"


def test_write_episode_creates_week_folder_with_description(storage):
    r = episodes.write_episode(storage, Summary("T", "D", "b"), session_id="abcdef123", project="/p",
                               started=datetime(2026, 11, 13, tzinfo=timezone.utc))
    assert r["concept_id"] == "episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12"
    idx = OKFDocument.parse(storage.read_text("episodes/2026-11-09_2026-11-15/_index.md"))
    assert idx.frontmatter["description"].startswith("Claude Code sessions in 2026-W46")


def test_write_episode_resumes_legacy_flat_file_in_place(storage):
    storage.write_text(
        "episodes/2026-11-13-abcdef12.md",
        "---\ntype: episode\ntitle: Old\nsession_id: abcdef123\ntimestamp: '2026-11-13T00:00:00Z'\n---\nold\n",
    )
    r = episodes.write_episode(storage, Summary("T2", "", "b2"), session_id="abcdef123", project="/p",
                               started=datetime(2026, 11, 13, tzinfo=timezone.utc))
    assert r["action"] == "updated" and r["concept_id"] == "episodes/2026-11-13-abcdef12"
    assert not storage.exists("episodes/2026-11-09_2026-11-15/2026-11-13-abcdef12.md")
    assert OKFDocument.parse(storage.read_text("episodes/2026-11-13-abcdef12.md")).body.strip() == "b2"

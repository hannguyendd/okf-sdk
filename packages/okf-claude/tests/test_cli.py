import json

import pytest

from okf_claude import cli, installer


def test_setup_end_to_end_without_mcp(tmp_path, okf_home, monkeypatch, capsys):
    monkeypatch.setattr(installer, "_bin", lambda name: f"/venv/bin/{name}")
    project = tmp_path / "proj"
    cli.main(["setup", "-w", "team", "--project", str(project), "--no-mcp"])
    out = capsys.readouterr().out
    assert "created workspace 'team'" in out and "installed hooks" in out
    settings = json.loads((project / ".claude" / "settings.local.json").read_text())
    assert "session-start" in settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]


def test_setup_no_create_fails_cleanly(tmp_path, okf_home, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["setup", "-w", "team", "--project", str(tmp_path), "--no-create", "--no-mcp"])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "no workspace 'team'" in err
    assert "drop --no-create" in err and "--create " not in err


def _make_v1(okf_home, name="team"):
    d = okf_home / "workspaces" / name / ".okf"
    d.mkdir(parents=True)
    (d / "workspace.json").write_text('{"version": 1, "bundles": {}}')


@pytest.mark.parametrize("flags", [[], ["--no-create"]])
def test_setup_refuses_v1_workspace(tmp_path, okf_home, capsys, flags):
    _make_v1(okf_home)
    project = tmp_path / "proj"
    with pytest.raises(SystemExit) as exc:
        cli.main(["setup", "-w", "team", "--project", str(project), "--no-mcp", *flags])
    assert exc.value.code == 1
    assert "okf-migrate-v2" in capsys.readouterr().err
    assert not (project / ".claude").exists()


def test_setup_rejects_bad_server_env(tmp_path, okf_home):
    with pytest.raises(SystemExit):
        cli.main(["setup", "-w", "t", "--project", str(tmp_path), "--server-env", "NOEQUALS"])


def test_stale_bundle_hook_arg_exits_zero_and_logs(okf_home):
    from okf_claude import episodes

    with pytest.raises(SystemExit) as e:
        cli.main(["hook", "session-start", "--workspace", "w", "--bundle", "b"])
    assert e.value.code == 0
    log = episodes.log_path().read_text()
    assert "re-run okf-claude setup" in log and "--bundle" in log


def test_setup_passes_weeks_to_hook(tmp_path, okf_home, monkeypatch):
    monkeypatch.setattr(installer, "_bin", lambda name: f"/venv/bin/{name}")
    project = tmp_path / "proj"
    cli.main(["setup", "-w", "team", "--project", str(project), "--no-mcp", "--weeks", "2"])
    settings = json.loads((project / ".claude" / "settings.local.json").read_text())
    assert "--weeks 2" in settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]


def _due_week(storage):
    storage.write_text(
        "episodes/2026-11-30_2026-12-06/a.md",
        "---\ntype: episode\ntitle: A\nproject: /p\ntimestamp: '2026-12-01T00:00:00Z'\n---\nx\n",
    )


def test_cli_summarize_weeks_dry_run(storage, capsys):
    _due_week(storage)
    cli.main(["summarize-weeks", "-w", "team", "--project", "/p", "--dry-run"])
    out = capsys.readouterr().out
    assert "would-write episodes/2026-11-30_2026-12-06/summary-p-" in out
    assert not any(e.name.startswith("summary-") for e in storage.list_dir("episodes/2026-11-30_2026-12-06"))


def test_cli_summarize_weeks_writes_with_model(storage, capsys, monkeypatch):
    from okf_claude import summaries
    from okf_claude.episodes import Summary

    _due_week(storage)
    seen = []
    monkeypatch.setattr(summaries, "summarize_week_with_claude",
                        lambda text, model="haiku": seen.append(model) or Summary("W", "", "b"))
    cli.main(["summarize-weeks", "-w", "team", "--all-projects", "--model", "sonnet"])
    assert "created episodes/2026-11-30_2026-12-06/summary-p-" in capsys.readouterr().out
    assert seen == ["sonnet"]


def test_cli_summarize_weeks_unknown_workspace_exits_1(okf_home, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["summarize-weeks", "-w", "nope", "--project", "/p"])
    assert exc.value.code == 1


def test_cli_migrate_episodes(storage, capsys):
    storage.write_text("episodes/2026-11-05-b.md",
                       "---\ntype: episode\ntitle: b\ntimestamp: '2026-11-05T00:00:00Z'\n---\nx\n")
    cli.main(["migrate-episodes", "-w", "team", "--dry-run"])
    assert "would move episodes/2026-11-05-b -> episodes/2026-11-02_2026-11-08/2026-11-05-b" in capsys.readouterr().out
    cli.main(["migrate-episodes", "-w", "team"])
    out = capsys.readouterr().out
    assert "episodes/2026-11-05-b -> episodes/2026-11-02_2026-11-08/2026-11-05-b" in out and "1 episode" in out
    assert storage.exists("episodes/2026-11-02_2026-11-08/2026-11-05-b.md")


def test_cli_migrate_episodes_reports_failures_and_exits_1(storage, capsys):
    for name in ["2026-11-05-a", "2026-11-06-b"]:
        storage.write_text(f"episodes/{name}.md",
                           f"---\ntype: episode\ntitle: {name}\ntimestamp: '2026-11-05T00:00:00Z'\n---\nx\n")
    storage.write_text("episodes/2026-11-02_2026-11-08/2026-11-05-a.md", "---\ntype: episode\n---\nx\n")
    with pytest.raises(SystemExit) as exc:
        cli.main(["migrate-episodes", "-w", "team"])
    assert exc.value.code == 1
    out, err = capsys.readouterr()
    assert "moved 1 episode" in out and "failed episodes/2026-11-05-a" in err

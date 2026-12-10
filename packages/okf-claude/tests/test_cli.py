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

import pytest

from okf_backend.embed_cli import main


@pytest.fixture
def okf_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OKF_HOME", str(home))
    monkeypatch.chdir(tmp_path)
    for key in ("PROVIDER", "MODEL", "URL", "API_KEY", "CACHE_DIR", "MAX_CHARS"):
        monkeypatch.delenv(f"OKF_EMBEDDING_{key}", raising=False)
    return home


def test_downloads_configured_model(fake_fastembed, okf_home, monkeypatch, capsys):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "local")
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "BAAI/bge-small-en-v1.5" in out and "dim 2" in out and str(okf_home / "models") in out
    assert fake_fastembed.calls == [
        {"model_name": "BAAI/bge-small-en-v1.5", "cache_dir": str(okf_home / "models")}
    ]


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

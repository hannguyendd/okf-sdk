"""BackendSettings reads ``./.env`` and falls back to ``<OKF_HOME>/.env``."""

import pytest

from okf_backend.embeddings import LocalEmbeddingConfig
from okf_backend.settings import BackendSettings

_KEYS = ("OKF_EMBEDDING_URL", "OKF_EMBEDDING_MODEL", "OKF_EMBEDDING_API_KEY",
         "OKF_EMBEDDING_MAX_CHARS", "OKF_EMBEDDING_PROVIDER", "OKF_EMBEDDING_CACHE_DIR",
         "OKF_EMBEDDING_LOCAL_MODEL")


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    home, cwd = tmp_path / "home", tmp_path / "cwd"
    home.mkdir()
    cwd.mkdir()
    monkeypatch.setenv("OKF_HOME", str(home))
    monkeypatch.chdir(cwd)
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    return home, cwd


def test_reads_okf_home_env_file(dirs):
    home, _ = dirs
    (home / ".env").write_text("OKF_EMBEDDING_URL=http://home/v1\nOKF_EMBEDDING_MODEL=m\n")
    cfg = BackendSettings().embedding_config()
    assert (cfg.url, cfg.model) == ("http://home/v1", "m")


def test_cwd_env_file_wins_over_okf_home(dirs):
    home, cwd = dirs
    (home / ".env").write_text("OKF_EMBEDDING_URL=http://home/v1\nOKF_EMBEDDING_MODEL=m\n")
    (cwd / ".env").write_text("OKF_EMBEDDING_URL=http://cwd/v1\n")
    cfg = BackendSettings().embedding_config()
    assert (cfg.url, cfg.model) == ("http://cwd/v1", "m")


def test_real_env_wins_over_env_files(dirs, monkeypatch):
    home, cwd = dirs
    (home / ".env").write_text("OKF_EMBEDDING_URL=http://home/v1\nOKF_EMBEDDING_MODEL=m\n")
    (cwd / ".env").write_text("OKF_EMBEDDING_URL=http://cwd/v1\n")
    monkeypatch.setenv("OKF_EMBEDDING_URL", "http://real/v1")
    assert BackendSettings().embedding_url == "http://real/v1"


def test_no_env_files_disables_search(dirs):
    assert BackendSettings().embedding_config() is None


def test_explicit_none_skips_env_files(dirs):
    home, _ = dirs
    (home / ".env").write_text("OKF_EMBEDDING_URL=http://home/v1\nOKF_EMBEDDING_MODEL=m\n")
    assert BackendSettings(_env_file=None).embedding_config() is None


def test_local_provider_defaults(dirs):
    home, _ = dirs
    (home / ".env").write_text("OKF_EMBEDDING_PROVIDER=local\n")
    cfg = BackendSettings().embedding_config()
    assert cfg == LocalEmbeddingConfig(model="BAAI/bge-small-en-v1.5", cache_dir=str(home / "models"))


def test_local_provider_model_and_cache_dir_override(dirs, monkeypatch, tmp_path):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("OKF_EMBEDDING_LOCAL_MODEL", "intfloat/multilingual-e5-small")
    monkeypatch.setenv("OKF_EMBEDDING_CACHE_DIR", str(tmp_path / "c"))
    cfg = BackendSettings().embedding_config()
    assert (cfg.model, cfg.cache_dir) == ("intfloat/multilingual-e5-small", str(tmp_path / "c"))


def test_provider_is_case_insensitive_and_ignores_url(dirs, monkeypatch):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", " LOCAL ")
    monkeypatch.setenv("OKF_EMBEDDING_URL", "http://stale/v1")
    assert isinstance(BackendSettings().embedding_config(), LocalEmbeddingConfig)


def test_http_provider_unchanged_without_url(dirs):
    assert BackendSettings().embedding_config() is None


def test_unknown_provider_is_rejected(dirs, monkeypatch):
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "ollama")
    with pytest.raises(ValueError):  # pydantic ValidationError
        BackendSettings()


def test_local_provider_ignores_http_model_name(dirs, monkeypatch):
    # A leftover LM Studio / Ollama model name must not break the switch to local.
    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("OKF_EMBEDDING_MODEL", "text-embedding-mxbai-embed-large-v1")
    assert BackendSettings().embedding_config().model == "BAAI/bge-small-en-v1.5"


def test_local_cache_dir_expands_user(dirs, monkeypatch):
    from pathlib import Path

    monkeypatch.setenv("OKF_EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("OKF_EMBEDDING_CACHE_DIR", "~/okf-models")
    assert BackendSettings().embedding_config().cache_dir == str(Path.home() / "okf-models")

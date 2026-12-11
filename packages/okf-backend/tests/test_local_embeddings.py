import math
import sys
import threading

import pytest

from okf_backend.embeddings import (
    DEFAULT_LOCAL_MODEL,
    EmbeddingConfig,
    EmbeddingError,
    LocalEmbeddingConfig,
    embed_local,
    embedder_for,
    model_key,
)


def test_default_model():
    assert DEFAULT_LOCAL_MODEL == "BAAI/bge-small-en-v1.5"
    assert LocalEmbeddingConfig().model == DEFAULT_LOCAL_MODEL


def test_embed_local_returns_normalized_vectors_in_order(fake_fastembed):
    out = embed_local(["a", "bbb"], LocalEmbeddingConfig())
    assert len(out) == 2
    assert all(math.isclose(math.hypot(*v), 1.0) for v in out)
    assert out[0] != out[1]
    assert out[1][0] > out[0][0]  # "bbb" has the larger first component


def test_embed_local_empty_input(fake_fastembed):
    assert embed_local([], LocalEmbeddingConfig()) == []


def test_passes_model_and_cache_dir(fake_fastembed, tmp_path):
    embed_local(["x"], LocalEmbeddingConfig(model="m", cache_dir=str(tmp_path)))
    assert fake_fastembed.calls == [{"model_name": "m", "cache_dir": str(tmp_path)}]


def test_model_loaded_once_per_process(fake_fastembed):
    cfg = LocalEmbeddingConfig()
    embed_local(["x"], cfg)
    embed_local(["y"], cfg)
    assert len(fake_fastembed.calls) == 1


def test_model_loaded_once_across_threads(fake_fastembed):
    fake_fastembed.init_delay = 0.05
    cfg = LocalEmbeddingConfig()
    errors = []

    def run():
        try:
            embed_local(["x"], cfg)
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(fake_fastembed.calls) == 1


def test_missing_extra_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "fastembed", None)
    with pytest.raises(EmbeddingError, match=r"okf-backend\[local\]"):
        embed_local(["x"], LocalEmbeddingConfig())


@pytest.mark.parametrize("exc", [OSError("offline"), ValueError("unknown model")])
def test_load_failure_becomes_embedding_error(fake_fastembed, exc):
    fake_fastembed.raise_on_init = exc
    with pytest.raises(EmbeddingError, match="BAAI/bge-small-en-v1.5") as info:
        embed_local(["x"], LocalEmbeddingConfig())
    assert str(exc) in str(info.value)


def test_failed_load_fails_fast_then_retries_after_cooldown(fake_fastembed, monkeypatch):
    from okf_backend import embeddings

    now = [1000.0]
    monkeypatch.setattr(embeddings.time, "monotonic", lambda: now[0])
    fake_fastembed.raise_on_init = OSError("offline")
    with pytest.raises(EmbeddingError):
        embed_local(["x"], LocalEmbeddingConfig())
    with pytest.raises(EmbeddingError, match="offline"):  # within cooldown: no new attempt
        embed_local(["x"], LocalEmbeddingConfig())
    assert len(fake_fastembed.calls) == 1
    now[0] += embeddings.LOAD_RETRY_SECONDS + 1
    assert len(embed_local(["x"], LocalEmbeddingConfig())) == 1
    assert len(fake_fastembed.calls) == 2


def test_load_failure_hints_at_network_and_pre_fetch(fake_fastembed):
    fake_fastembed.raise_on_init = ValueError("Could not load model X from any source.")
    with pytest.raises(EmbeddingError, match="okf-embed-download") as info:
        embed_local(["x"], LocalEmbeddingConfig())
    assert "network" in str(info.value)
    assert "OKF_EMBEDDING_LOCAL_MODEL" in str(info.value)


def test_embedder_for_dispatches(fake_fastembed):
    assert len(embedder_for(LocalEmbeddingConfig())(["x"])) == 1
    assert callable(embedder_for(EmbeddingConfig(url="http://h/v1", model="m")))
    assert fake_fastembed.calls  # local path loaded the model


def test_model_key_distinguishes_providers():
    assert model_key(EmbeddingConfig(url="u", model="bge")) == "bge"
    assert model_key(LocalEmbeddingConfig(model="bge")) == "local:bge"

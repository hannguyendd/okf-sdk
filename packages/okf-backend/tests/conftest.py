"""Shared fixtures: a fake ``fastembed`` module so no test downloads a model."""

import sys
import threading
import time
import types

import pytest

from okf_backend import embeddings


class FakeFastembed:
    """Stands in for the ``fastembed`` package; records model constructions."""

    def __init__(self):
        self.calls: list[dict] = []
        self.raise_on_init: BaseException | None = None
        self.init_delay = 0.0
        self._lock = threading.Lock()
        fake = self

        class TextEmbedding:
            def __init__(self, model_name, cache_dir=None, **kw):
                if fake.init_delay:
                    time.sleep(fake.init_delay)
                with fake._lock:
                    fake.calls.append({"model_name": model_name, "cache_dir": cache_dir})
                if fake.raise_on_init is not None:
                    exc, fake.raise_on_init = fake.raise_on_init, None
                    raise exc

            def embed(self, texts, batch_size=256, **kw):
                for t in texts:
                    yield [float(len(t)), 1.0]

        self.module = types.ModuleType("fastembed")
        self.module.TextEmbedding = TextEmbedding


@pytest.fixture
def fake_fastembed(monkeypatch):
    fake = FakeFastembed()
    monkeypatch.setitem(sys.modules, "fastembed", fake.module)
    return fake


@pytest.fixture(autouse=True)
def _fresh_model_cache(monkeypatch):
    """Each test starts with no locally loaded embedding models."""
    monkeypatch.setattr(embeddings, "_MODELS", {})
    monkeypatch.setattr(embeddings, "_FAILED", {})

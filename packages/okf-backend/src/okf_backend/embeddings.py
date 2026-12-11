"""Embedding providers for semantic search.

Two providers: ``http`` posts to an OpenAI-compatible ``/embeddings`` endpoint
(e.g. Ollama or LM Studio); ``local`` runs a fastembed (ONNX) model in-process,
downloaded on first use. ``local`` needs the optional ``okf-backend[local]``
extra; fastembed is imported only when a local model is first loaded.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

DEFAULT_LOCAL_MODEL = "BAAI/bge-small-en-v1.5"
INSTALL_HINT = (
    "local embeddings need the optional extra: install okf-backend[local]"
    " (in this repo: uv sync --all-packages --extra local)"
)


class EmbeddingError(RuntimeError):
    """The embedding server was unreachable or returned an unusable response."""


@dataclass(frozen=True)
class EmbeddingConfig:
    url: str  # base URL incl. any version prefix; ``/embeddings`` is appended
    model: str
    api_key: str | None = None
    timeout: float = 30.0
    batch_size: int = 32


@dataclass(frozen=True)
class LocalEmbeddingConfig:
    """An in-process fastembed model; ``cache_dir`` is where it is downloaded."""

    model: str = DEFAULT_LOCAL_MODEL
    cache_dir: str | None = None
    batch_size: int = 32


AnyEmbeddingConfig = EmbeddingConfig | LocalEmbeddingConfig


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else list(vector)


def _embed_batch(
    batch: list[str], config: EmbeddingConfig, client: httpx.Client
) -> list[list[float]]:
    endpoint = f"{config.url.rstrip('/')}/embeddings"
    headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
    try:
        response = client.post(
            endpoint,
            json={"model": config.model, "input": batch},
            headers=headers,
        )
        response.raise_for_status()
        data = sorted(response.json()["data"], key=lambda d: d["index"])
        vectors = [list(map(float, d["embedding"])) for d in data]
    except httpx.HTTPError as exc:
        raise EmbeddingError(f"embedding request to {endpoint} failed: {exc}") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise EmbeddingError(f"unexpected response from {endpoint}: {exc}") from exc
    if len(vectors) != len(batch):
        raise EmbeddingError(
            f"{endpoint} returned {len(vectors)} vectors for {len(batch)} inputs"
        )
    return vectors


def embed_texts(
    texts: list[str],
    config: EmbeddingConfig,
    *,
    client: httpx.Client | None = None,
) -> list[list[float]]:
    """Embed ``texts`` in batches; returns L2-normalized vectors in input order."""
    owned = client is None
    client = client or httpx.Client(timeout=config.timeout)
    try:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), config.batch_size):
            vectors.extend(
                _embed_batch(texts[start : start + config.batch_size], config, client)
            )
    finally:
        if owned:
            client.close()
    if len({len(v) for v in vectors}) > 1:
        raise EmbeddingError("embedding server returned vectors of differing dimensions")
    return [_normalize(v) for v in vectors]


# Loaded local models, one per (model, cache_dir) for the life of the process.
_MODELS: dict[tuple[str, str | None], object] = {}
_MODELS_LOCK = threading.Lock()
# A failed load (e.g. offline: fastembed retries for ~40 s before giving up) is
# remembered this long, so searches meanwhile fail fast instead of each waiting.
LOAD_RETRY_SECONDS = 60.0
_FAILED: dict[tuple[str, str | None], tuple[float, EmbeddingError]] = {}


def load_local_model(config: LocalEmbeddingConfig):
    """The fastembed ``TextEmbedding`` for ``config``, loading (and downloading) it once.

    Raises :class:`EmbeddingError` when the extra is missing or the model cannot
    be downloaded or loaded; after a failed load the same error is raised without
    a new attempt for ``LOAD_RETRY_SECONDS``, then the next call retries.
    """
    key = (config.model, config.cache_dir)
    model = _MODELS.get(key)
    if model is not None:
        return model
    with _MODELS_LOCK:
        model = _MODELS.get(key)
        if model is not None:
            return model
        failed = _FAILED.get(key)
        if failed is not None and time.monotonic() < failed[0]:
            raise failed[1]
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise EmbeddingError(INSTALL_HINT) from exc
        try:
            model = TextEmbedding(model_name=config.model, cache_dir=config.cache_dir)
        except Exception as exc:  # noqa: BLE001 - download/IO/unknown-model errors vary
            error = EmbeddingError(
                f"could not load local embedding model {config.model!r}: {exc}."
                " If it was never downloaded, check the network connection (or"
                " HF_ENDPOINT) and pre-fetch it with okf-embed-download; if the"
                " name is wrong, fix or unset OKF_EMBEDDING_LOCAL_MODEL"
            )
            error.__cause__ = exc
            _FAILED[key] = (time.monotonic() + LOAD_RETRY_SECONDS, error)
            raise error
        _FAILED.pop(key, None)
        _MODELS[key] = model
        return model


def embed_local(texts: list[str], config: LocalEmbeddingConfig) -> list[list[float]]:
    """Embed ``texts`` in-process; returns L2-normalized vectors in input order."""
    if not texts:
        return []
    model = load_local_model(config)
    try:
        vectors = [
            list(map(float, v)) for v in model.embed(texts, batch_size=config.batch_size)
        ]
    except Exception as exc:  # noqa: BLE001 - onnxruntime/tokenizer errors vary
        raise EmbeddingError(f"local embedding with {config.model!r} failed: {exc}") from exc
    if len(vectors) != len(texts):
        raise EmbeddingError(
            f"local model {config.model!r} returned {len(vectors)} vectors for {len(texts)} inputs"
        )
    return [_normalize(v) for v in vectors]


def embedder_for(config: AnyEmbeddingConfig) -> Callable[[list[str]], list[list[float]]]:
    """A ``texts -> vectors`` function for ``config``'s provider."""
    if isinstance(config, LocalEmbeddingConfig):
        return lambda texts: embed_local(texts, config)
    return lambda texts: embed_texts(texts, config)


def model_key(config: AnyEmbeddingConfig) -> str:
    """The model name the vector store records; local models get a ``local:`` prefix
    so switching provider with the same model name still rebuilds the store."""
    if isinstance(config, LocalEmbeddingConfig):
        return f"local:{config.model}"
    return config.model

"""Environment-driven settings shared by the OKF frontends."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from okf_core import okf_home
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from okf_backend.embeddings import (
    DEFAULT_LOCAL_MODEL,
    AnyEmbeddingConfig,
    EmbeddingConfig,
    LocalEmbeddingConfig,
)


def env_files() -> tuple[Path, ...]:
    """Dotenv files to read, lowest priority first: ``<OKF_HOME>/.env``, ``./.env``.

    The home file lets a server started from any directory (e.g. an ``okf-mcp``
    stdio server that Claude Code spawns in another project) find its settings.
    Real environment variables beat both; missing files are skipped.
    """
    return (okf_home() / ".env", Path(".env"))


class BackendSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OKF_", extra="ignore"
    )

    def __init__(self, **values: Any) -> None:
        # Resolved per instance so a changed OKF_HOME or cwd is honoured;
        # an explicit ``_env_file`` (including ``None``) still wins.
        values.setdefault("_env_file", env_files())
        super().__init__(**values)

    # Semantic search. Vectors live in ``<workspace>/.okf/vectors.db``.
    # ``http`` (default): set ``embedding_url`` (an OpenAI-compatible base URL
    # including any ``/v1`` prefix) and ``embedding_model``, else search is off.
    # ``local``: an in-process fastembed model (needs ``okf-backend[local]``),
    # ``embedding_local_model`` (default DEFAULT_LOCAL_MODEL), downloaded into
    # ``embedding_cache_dir`` (default ``<OKF_HOME>/models``). The url and
    # ``embedding_model`` (a server's model name) are ignored, so flipping the
    # provider never feeds an LM Studio/Ollama name to fastembed.
    embedding_provider: Literal["http", "local"] = "http"
    embedding_local_model: str | None = None
    embedding_cache_dir: Path | None = None
    embedding_url: str | None = None
    embedding_model: str | None = None
    embedding_api_key: str | None = None
    embedding_max_chars: int = 6000

    # Audit trail: record every MCP tool call / REST request in
    # ``<workspace>/.okf/audit.db``. ``OKF_AUDIT=0`` disables it.
    audit: bool = True

    @field_validator("embedding_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    def embedding_config(self) -> AnyEmbeddingConfig | None:
        """The embedding config for the chosen provider, or ``None`` when search is
        off (``http`` without both url and model)."""
        if self.embedding_provider == "local":
            return LocalEmbeddingConfig(
                model=self.embedding_local_model or DEFAULT_LOCAL_MODEL,
                cache_dir=str(
                    (self.embedding_cache_dir or okf_home() / "models").expanduser()
                ),
            )
        if self.embedding_url and self.embedding_model:
            return EmbeddingConfig(
                url=self.embedding_url,
                model=self.embedding_model,
                api_key=self.embedding_api_key,
            )
        return None

"""``okf-embed-download``: fetch the local embedding model ahead of the first search.

Uses the same settings as search (``OKF_EMBEDDING_PROVIDER=local``,
``OKF_EMBEDDING_LOCAL_MODEL``, ``OKF_EMBEDDING_CACHE_DIR``), loads the model into the
cache and embeds one word to prove it works.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys

from okf_backend.embeddings import EmbeddingError, LocalEmbeddingConfig, embed_local
from okf_backend.settings import BackendSettings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="okf-embed-download", description=__doc__)
    p.add_argument("--model", help="model to fetch instead of OKF_EMBEDDING_LOCAL_MODEL")
    args = p.parse_args(argv)

    config = BackendSettings().embedding_config()
    if not isinstance(config, LocalEmbeddingConfig):
        print(
            "okf-embed-download: the local model is not enabled; set OKF_EMBEDDING_PROVIDER=local",
            file=sys.stderr,
        )
        return 2
    if args.model:
        config = dataclasses.replace(config, model=args.model)
    try:
        [vector] = embed_local(["ok"], config)
    except EmbeddingError as exc:
        print(f"okf-embed-download: {exc}", file=sys.stderr)
        return 1
    print(f"model {config.model} ready (dim {len(vector)}) in {config.cache_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

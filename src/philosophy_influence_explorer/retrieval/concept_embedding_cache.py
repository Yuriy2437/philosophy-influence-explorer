"""Keep concept text embeddings between runs in a small JSON file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol


class _HasModelInfo(Protocol):
    @property
    def model_info(self) -> object:
        """Describe the embedding model."""


def model_key(provider: _HasModelInfo) -> dict[str, object]:
    """Identify the embedding model a cache belongs to."""
    info = provider.model_info
    return {
        "provider": info.provider,  # type: ignore[attr-defined]
        "model": info.model,  # type: ignore[attr-defined]
        "dimensions": info.dimensions,  # type: ignore[attr-defined]
    }


def load_cache(
    path: Path | None, provider: _HasModelInfo
) -> dict[str, list[float]]:
    """Read cached vectors made by the same model, else return an empty cache."""
    if path is None or not path.exists():
        return {}

    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("model") != model_key(provider):
        return {}

    return {
        str(text): [float(x) for x in vector]
        for text, vector in data.get("vectors", {}).items()
    }


def save_cache(
    path: Path | None,
    provider: _HasModelInfo,
    cache: dict[str, list[float]],
) -> None:
    """Write the vectors together with the model that produced them."""
    if path is None:
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"model": model_key(provider), "vectors": cache}
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    temporary.replace(path)

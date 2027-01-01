"""Tests for the concept embedding cache file."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from philosophy_influence_explorer.retrieval.concept_embedding_cache import (
    load_cache,
    model_key,
    save_cache,
)


def _provider(model: str = "bge-m3:567m", dimensions: int = 3) -> SimpleNamespace:
    return SimpleNamespace(
        model_info=SimpleNamespace(
            provider="ollama", model=model, dimensions=dimensions
        )
    )


def test_cache_round_trips_vectors_and_unicode(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "cache.json"
    cache = {"свобода человека": [0.1, 0.2, 0.3]}

    save_cache(path, _provider(), cache)

    assert load_cache(path, _provider()) == cache
    assert "свобода человека" in path.read_text(encoding="utf-8")
    assert not path.with_suffix(".json.tmp").exists()


def test_cache_of_another_model_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    save_cache(path, _provider(), {"зло": [1.0, 0.0, 0.0]})

    assert load_cache(path, _provider(model="other")) == {}
    assert load_cache(path, _provider(dimensions=4)) == {}


def test_missing_or_disabled_cache_is_empty_and_save_is_a_no_op(
    tmp_path: Path,
) -> None:
    assert load_cache(None, _provider()) == {}
    assert load_cache(tmp_path / "absent.json", _provider()) == {}

    save_cache(None, _provider(), {"зло": [1.0]})

    assert list(tmp_path.iterdir()) == []


def test_model_key_describes_the_model() -> None:
    assert model_key(_provider()) == {
        "provider": "ollama",
        "model": "bge-m3:567m",
        "dimensions": 3,
    }
    data = json.loads(
        json.dumps({"model": model_key(_provider()), "vectors": {}})
    )
    assert data["model"]["dimensions"] == 3

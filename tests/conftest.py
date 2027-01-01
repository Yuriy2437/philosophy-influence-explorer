"""Shared test fixtures."""

from __future__ import annotations

import pytest

_AMBIENT_CONCEPT_ENV = (
    "CONCEPT_RETRIEVAL_MODE",
    "CONCEPT_EMBEDDING_CACHE_PATH",
)


def _clear_settings_cache() -> None:
    try:
        from philosophy_influence_explorer.config import get_settings
    except ImportError:
        return

    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _isolate_concept_environment(monkeypatch: pytest.MonkeyPatch):
    """Keep shell variables of a manual API run out of unit tests."""
    for name in _AMBIENT_CONCEPT_ENV:
        monkeypatch.delenv(name, raising=False)

    _clear_settings_cache()
    yield
    _clear_settings_cache()

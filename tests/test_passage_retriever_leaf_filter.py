"""Tests for the short OCR page filter of PassageRetriever."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageRetriever,
    PassageSearchFilters,
)


class FakeSession:
    def __init__(self, calls: list[dict]) -> None:
        self._calls = calls

    def __enter__(self) -> FakeSession:
        return self

    def __exit__(self, *exc_info) -> None:
        return None

    def run(self, query: str, **params):
        self._calls.append({"query": query, **params})
        return []


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def session(self) -> FakeSession:
        return FakeSession(self.calls)

    def retrieval_query(self, cypher: str) -> str:
        return cypher


class FakeProvider:
    model_info = SimpleNamespace(provider="fake", model="fake-model", dimensions=3)

    def embed_query(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3]


def search(filters: PassageSearchFilters | None) -> dict:
    client = FakeClient()
    retriever = PassageRetriever(client=client, provider=FakeProvider())
    retriever.search("query", filters=filters)
    assert len(client.calls) == 1
    return client.calls[0]


def test_leaf_filter_is_off_by_default() -> None:
    assert search(None)["min_leaf_chars"] is None
    assert search(PassageSearchFilters())["min_leaf_chars"] is None


def test_leaf_filter_value_reaches_the_query() -> None:
    call = search(PassageSearchFilters(min_leaf_chars=100))

    assert call["min_leaf_chars"] == 100
    assert "$min_leaf_chars" in call["query"]
    assert "':leaf'" in call["query"]


def test_leaf_filter_zero_means_disabled() -> None:
    call = search(PassageSearchFilters(min_leaf_chars=0))

    assert call["min_leaf_chars"] is None


def test_negative_leaf_limit_is_rejected() -> None:
    with pytest.raises(ValueError, match="min_leaf_chars"):
        PassageSearchFilters(min_leaf_chars=-1).normalized()

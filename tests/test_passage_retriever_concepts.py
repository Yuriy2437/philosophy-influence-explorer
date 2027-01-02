"""Tests that passage concepts come only from accepted DISCUSSES edges."""

from __future__ import annotations

from types import SimpleNamespace

from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageRetriever,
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


def _call() -> dict:
    client = FakeClient()
    PassageRetriever(client=client, provider=FakeProvider()).search("query")
    assert len(client.calls) == 1
    return client.calls[0]


def test_only_reviewed_and_curated_edges_are_passed_to_the_query() -> None:
    assert _call()["allowed_edge_statuses"] == ["reviewed", "curated"]


def test_query_filters_edges_inside_the_optional_match() -> None:
    query = _call()["query"]
    optional = query.index("OPTIONAL MATCH")

    assert "[edge:DISCUSSES]" in query
    assert "WHERE edge.review_status IN $allowed_edge_statuses" in query
    assert query.index("$allowed_edge_statuses") > optional
    assert query.index("$allowed_edge_statuses") < query.index("collect(")



def test_unfiltered_search_limits_before_collecting_concepts() -> None:
    query = _call()["query"]

    assert query.index("vector.similarity.cosine(") < query.index("LIMIT $limit")
    assert query.index("LIMIT $limit") < query.index("OPTIONAL MATCH")
    assert "WITH node, score, collect(" in query
    assert "ORDER BY score DESC, node.id ASC" in query
    assert "ORDER BY score DESC, id ASC" in query


def test_unfiltered_search_preserves_pages_without_accepted_concepts() -> None:
    query = _call()["query"]

    after_limit = query[query.index("LIMIT $limit"):]
    assert "OPTIONAL MATCH" in after_limit
    assert "WHERE edge.review_status IN $allowed_edge_statuses" in after_limit
    assert "WHERE $concept_family IS NULL" not in query
    assert "WHERE size(concepts)" not in query


def test_family_filter_keeps_original_filter_before_ranking() -> None:
    from philosophy_influence_explorer.retrieval.passage_retriever import (
        PassageSearchFilters,
    )

    client = FakeClient()
    PassageRetriever(client=client, provider=FakeProvider()).search(
        "query",
        filters=PassageSearchFilters(concept_family="dialectic"),
    )
    assert len(client.calls) == 1
    call = client.calls[0]
    query = call["query"]

    assert call["concept_family"] == "dialectic"
    assert call["allowed_edge_statuses"] == ["reviewed", "curated"]
    assert query.index("OPTIONAL MATCH") < query.index("collect(")
    assert query.index("collect(") < query.index("WHERE $concept_family IS NULL")
    assert query.index("WHERE $concept_family IS NULL") < query.index(
        "vector.similarity.cosine("
    )
    assert query.index("vector.similarity.cosine(") < query.index("LIMIT $limit")

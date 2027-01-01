"""Tests for concept context inside SemanticGraphRetriever."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptContextResult,
)
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageSearchFilters,
)
from philosophy_influence_explorer.retrieval.semantic_graph_retriever import (
    SemanticGraphRetriever,
)


class FakePassageRetriever:
    def __init__(self, ids: list[str]) -> None:
        self.ids = ids

    def search(self, query: str, **kwargs: object) -> list[SimpleNamespace]:
        return [SimpleNamespace(id=passage_id) for passage_id in self.ids]


class FakeGraphRetriever:
    def __init__(self, ids: list[str]) -> None:
        self.ids = ids
        self.seed_ids: list[str] = []

    def expand(
        self, seed_ids: list[str], **kwargs: object
    ) -> list[SimpleNamespace]:
        self.seed_ids = list(seed_ids)
        return [
            SimpleNamespace(passage=SimpleNamespace(id=passage_id))
            for passage_id in self.ids
        ]


class FakeConceptRetriever:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.error: Exception | None = None

    def retrieve(self, query: str, **kwargs: object) -> ConceptContextResult:
        self.calls.append((query, kwargs))
        if self.error is not None:
            raise self.error
        return ConceptContextResult(
            matches=("match",), paths=("path-1", "path-2")  # type: ignore[arg-type]
        )


class CountingBudget:
    def __init__(self) -> None:
        self.checks = 0

    def check(self) -> None:
        self.checks += 1


def _retriever(
    seeds: list[str],
    graph: list[str],
    concept: FakeConceptRetriever | None,
) -> SemanticGraphRetriever:
    return SemanticGraphRetriever(
        passage_retriever=FakePassageRetriever(seeds),  # type: ignore[arg-type]
        graph_context_retriever=FakeGraphRetriever(graph),  # type: ignore[arg-type]
        concept_retriever=concept,  # type: ignore[arg-type]
    )


def test_result_has_no_concept_context_without_a_concept_retriever() -> None:
    result = _retriever(["a", "b"], ["c"], None).retrieve("  свобода  ")

    assert result.concept_matches == ()
    assert result.concept_context == ()
    assert len(result.semantic_passages) == 2
    assert len(result.graph_context) == 1


def test_concept_retriever_gets_query_filters_limits_and_covered_ids() -> None:
    concept = FakeConceptRetriever()
    filters = PassageSearchFilters(language=" ru ", is_verbatim=True)

    result = _retriever(["a", "b", "a"], ["c", "b", "d"], concept).retrieve(
        "  свобода  ",
        filters=filters,
        concept_limit=3,
        concept_passage_limit=4,
    )

    assert len(concept.calls) == 1
    query, kwargs = concept.calls[0]
    assert query == "свобода"
    assert kwargs["concept_limit"] == 3
    assert kwargs["per_concept_limit"] == 4
    assert kwargs["exclude_ids"] == ["a", "b", "c", "d"]
    assert kwargs["filters"] == filters.normalized()
    assert result.concept_matches == ("match",)
    assert result.concept_context == ("path-1", "path-2")


def test_concept_retriever_is_skipped_without_semantic_matches() -> None:
    concept = FakeConceptRetriever()

    result = _retriever([], [], concept).retrieve("свобода")

    assert concept.calls == []
    assert result.concept_context == ()


def test_concept_stage_is_checked_against_the_budget() -> None:
    without = CountingBudget()
    _retriever(["a"], ["b"], None).retrieve(
        "свобода", budget=without  # type: ignore[arg-type]
    )
    with_concept = CountingBudget()
    _retriever(["a"], ["b"], FakeConceptRetriever()).retrieve(
        "свобода", budget=with_concept  # type: ignore[arg-type]
    )

    assert with_concept.checks == without.checks + 1


def test_concept_errors_propagate() -> None:
    concept = FakeConceptRetriever()
    concept.error = RuntimeError("Unable to retrieve concept context.")

    with pytest.raises(RuntimeError, match="concept context"):
        _retriever(["a"], [], concept).retrieve("свобода")


@pytest.mark.parametrize(
    ("argument", "message"),
    [
        ("concept_limit", "concept_limit must be at least 1"),
        ("concept_passage_limit", "concept_passage_limit must be at least 1"),
    ],
)
def test_concept_limits_are_validated(argument: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _retriever(["a"], [], None).retrieve("свобода", **{argument: 0})

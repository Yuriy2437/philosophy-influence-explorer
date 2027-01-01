"""Unit tests for matching concepts to a query by embedding similarity."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import pytest
from neo4j import Query

from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptRetriever,
    SemanticConceptMatcher,
    concept_texts,
)
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageConcept,
)


def _concept(slug: str, label_ru: str, label_en: str = "") -> PassageConcept:
    return PassageConcept(
        id=f"concept:{slug}",
        canonical_label=label_en or slug,
        concept_family="test",
        label_en=label_en,
        label_ru=label_ru,
        label_de="",
    )


FREEDOM = _concept("freedom", "свобода человека", "human freedom")
EVIL = _concept("evil", "зло и теодицея", "evil")
NAME = _concept("divine-name", "имя Бога", "divine name")
CONCEPTS = [EVIL, FREEDOM, NAME]
ALIASES = {"concept:freedom": ("свобода воли", "ЕСТЬ свобода")}

VECTORS: dict[str, tuple[float, ...]] = {
    "свобода человека": (1.0, 0.0, 0.0),
    "human freedom": (0.9, 0.1, 0.0),
    "свобода воли": (0.8, 0.6, 0.0),
    "есть свобода": (0.1, 0.2, -0.3),
    "зло и теодицея": (0.0, 1.0, 0.0),
    "evil": (0.0, 0.9, 0.1),
    "имя Бога": (0.0, 0.0, 1.0),
    "divine name": (0.0, 0.1, 0.9),
    "может ли человек выбирать": (0.9, 0.3, 0.0),
    "зло в мире": (0.1, 0.95, 0.0),
    "погода": (0.3, 0.3, 0.3),
}


class FakeProvider:
    def __init__(self) -> None:
        self.document_calls = 0
        self.batch_sizes: list[int] = []

    def embed_documents(
        self, texts: Sequence[str]
    ) -> list[tuple[float, ...]]:
        self.document_calls += 1
        self.batch_sizes.append(len(texts))
        return [VECTORS.get(text) or VECTORS[text.lower()] for text in texts]

    def embed_query(self, text: str) -> tuple[float, ...]:
        return VECTORS[text]


def test_concept_texts_are_distinct_and_include_aliases() -> None:
    concept = PassageConcept(
        id="concept:freedom",
        canonical_label="freedom",
        concept_family="test",
        label_en="Freedom",
        label_ru="свобода",
        label_de="",
    )

    assert concept_texts(concept, {concept.id: (" Свобода ", "воля", "")}) == [
        "свобода",
        "Freedom",
        "воля",
    ]


def test_rank_scores_a_concept_by_its_best_text() -> None:
    matcher = SemanticConceptMatcher(FakeProvider(), CONCEPTS, ALIASES)

    ranked = matcher.rank("может ли человек выбирать")

    assert [match.concept.id for match in ranked] == [
        "concept:freedom",
        "concept:evil",
        "concept:divine-name",
    ]
    assert ranked[0].matched_stems == ("human freedom",)
    assert ranked[0].score > ranked[1].score > ranked[2].score


def test_match_applies_min_score_margin_and_limit() -> None:
    matcher = SemanticConceptMatcher(FakeProvider(), CONCEPTS, ALIASES)

    assert [
        match.concept.id
        for match in matcher.match("зло в мире", min_score=0.5)
    ] == ["concept:evil"]
    assert matcher.match("погода", min_score=0.9) == []
    assert (
        len(matcher.match("погода", min_score=0.0, margin=1.0, limit=2)) == 2
    )


def test_match_rejects_invalid_limit() -> None:
    matcher = SemanticConceptMatcher(FakeProvider(), CONCEPTS, ALIASES)

    with pytest.raises(ValueError, match="limit must be at least 1"):
        matcher.match("зло в мире", limit=0)


def test_matcher_rejects_wrong_vector_count_and_empty_input() -> None:
    class ShortProvider(FakeProvider):
        def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
            return [(1.0, 0.0, 0.0)]

    with pytest.raises(RuntimeError, match="different number of vectors"):
        SemanticConceptMatcher(ShortProvider(), CONCEPTS, ALIASES)

    blank = PassageConcept(
        id="concept:blank",
        canonical_label="",
        concept_family="test",
        label_en="",
        label_ru="",
        label_de="",
    )
    with pytest.raises(ValueError, match="no concept labels"):
        SemanticConceptMatcher(FakeProvider(), [blank])


class FakeSession:
    def __init__(self, responses: list[list[dict[str, object]]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, object]]] = []

    def run(self, query: Query, **parameters: object) -> list[dict[str, object]]:
        self.calls.append((str(query), parameters))
        return self.responses.pop(0)


class FakeClient:
    def __init__(self, responses: list[list[dict[str, object]]]) -> None:
        self.fake_session = FakeSession(responses)

    @contextmanager
    def session(self) -> Iterator[FakeSession]:
        yield self.fake_session

    def retrieval_query(self, cypher: str) -> Query:
        return Query(cypher)


def _concept_records() -> list[dict[str, object]]:
    return [
        {
            "concept": {
                "id": concept.id,
                "canonical_label": concept.canonical_label,
                "concept_family": concept.concept_family,
                "label_en": concept.label_en,
                "label_ru": concept.label_ru,
                "label_de": concept.label_de,
            }
        }
        for concept in CONCEPTS
    ]


def test_retriever_requires_a_valid_mode_and_provider() -> None:
    client = FakeClient([])

    with pytest.raises(ValueError, match="match_mode"):
        ConceptRetriever(client=client, match_mode="fuzzy")
    with pytest.raises(ValueError, match="needs an embedding provider"):
        ConceptRetriever(client=client, match_mode="semantic")


def test_semantic_retriever_matches_by_meaning_and_embeds_labels_once() -> None:
    provider = FakeProvider()
    client = FakeClient([_concept_records(), [], []])
    retriever = ConceptRetriever(
        client=client,
        aliases=ALIASES,
        provider=provider,
        match_mode="semantic",
        min_semantic_score=0.5,
    )

    first = retriever.retrieve("может ли человек выбирать")
    second = retriever.retrieve("зло в мире")

    assert [m.concept.id for m in first.matches] == ["concept:freedom"]
    assert [m.concept.id for m in second.matches] == ["concept:evil"]
    assert provider.document_calls == 1
    calls = client.fake_session.calls
    assert len(calls) == 3
    assert calls[1][1]["concept_ids"] == ["concept:freedom"]
    assert calls[2][1]["concept_ids"] == ["concept:evil"]


def test_rank_concepts_returns_the_top_scores() -> None:
    client = FakeClient([_concept_records()])
    retriever = ConceptRetriever(
        client=client,
        provider=FakeProvider(),
        match_mode="semantic",
    )

    top = retriever.rank_concepts("зло в мире", top=2)

    assert [match.concept.id for match in top] == [
        "concept:evil",
        "concept:freedom",
    ]
    with pytest.raises(ValueError, match="top must be at least 1"):
        retriever.rank_concepts("зло в мире", top=0)


def test_matcher_embeds_texts_in_batches_and_keeps_order() -> None:
    provider = FakeProvider()

    matcher = SemanticConceptMatcher(
        provider, CONCEPTS, ALIASES, batch_size=3
    )

    assert matcher.text_count == 8
    assert provider.batch_sizes == [3, 3, 2]
    assert matcher.rank("может ли человек выбирать")[0].concept.id == (
        "concept:freedom"
    )


def test_matcher_rejects_invalid_batch_size() -> None:
    with pytest.raises(ValueError, match="batch_size must be at least 1"):
        SemanticConceptMatcher(FakeProvider(), CONCEPTS, batch_size=0)


def test_prepare_embeds_labels_once_and_is_zero_for_lexical_mode() -> None:
    provider = FakeProvider()
    semantic = ConceptRetriever(
        client=FakeClient([_concept_records()]),
        aliases=ALIASES,
        provider=provider,
        match_mode="semantic",
        embedding_batch_size=4,
    )

    assert semantic.prepare() == 8
    assert semantic.prepare() == 8
    assert provider.batch_sizes == [4, 4]
    assert ConceptRetriever(client=FakeClient([])).prepare() == 0


def test_matcher_reuses_and_fills_the_embedding_cache() -> None:
    cache: dict[str, Sequence[float]] = {}
    first = FakeProvider()
    SemanticConceptMatcher(first, CONCEPTS, ALIASES, cache=cache)
    assert sum(first.batch_sizes) == 8
    assert len(cache) == 8

    second = FakeProvider()
    matcher = SemanticConceptMatcher(second, CONCEPTS, ALIASES, cache=cache)
    assert second.batch_sizes == []
    assert matcher.rank("зло в мире")[0].concept.id == "concept:evil"

    partial = dict(list(cache.items())[:5])
    third = FakeProvider()
    SemanticConceptMatcher(third, CONCEPTS, ALIASES, cache=partial)
    assert sum(third.batch_sizes) == 3
    assert len(partial) == 8

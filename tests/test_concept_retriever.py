"""Unit tests for query-to-concept matching and concept passage retrieval."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from neo4j import Query
from neo4j.exceptions import Neo4jError

from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptRetriever,
    load_aliases,
    match_concepts,
)
from philosophy_influence_explorer.retrieval.passage_indexer import DATASET_ID
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageConcept,
    PassageSearchFilters,
)


def _concept(
    slug: str, label_ru: str, label_en: str = ""
) -> PassageConcept:
    return PassageConcept(
        id=f"concept:{slug}",
        canonical_label=label_en or slug,
        concept_family="test",
        label_en=label_en,
        label_ru=label_ru,
        label_de="",
    )


CONCEPTS = [
    _concept("all-unity", "всеединство", "all-unity"),
    _concept("god-beyond-being", "Бог выше бытия", "supra esse"),
    _concept("nothing", "ничто и небытие", "nothing"),
    _concept("possest", "сущая возможность", "possest"),
    _concept("non-aliud", "неиное", "non aliud"),
    _concept("divine-name", "имя Бога", "divine name"),
]
ALIASES = {
    "concept:all-unity": ("единство всего", "все содержится в едином"),
    "concept:god-beyond-being": ("сверхсущее", "по ту сторону бытия"),
    "concept:non-aliud": ("не-иное",),
}


def _ids(query: str, **kwargs: object) -> list[str]:
    return [
        match.concept.id
        for match in match_concepts(query, CONCEPTS, ALIASES, **kwargs)
    ]


def test_match_uses_aliases_for_differently_worded_queries() -> None:
    assert _ids("Бог по ту сторону бытия, сверхсущее") == [
        "concept:god-beyond-being"
    ]
    assert _ids("Единство всего: все содержится в едином") == [
        "concept:all-unity"
    ]


def test_match_splits_negation_prefixes() -> None:
    assert _ids("Не-иное: Бог как то, что не иное") == ["concept:non-aliud"]
    assert _ids("Ничто и небытие в Боге") == ["concept:nothing"]


def test_match_ignores_stopwords_and_unrelated_queries() -> None:
    assert _ids("Бог") == []
    assert _ids("") == []
    assert _ids("политика и экономика") == []


def test_match_drops_weak_secondary_concepts_and_respects_limit() -> None:
    assert _ids("Ничто и небытие в Боге", limit=3) == ["concept:nothing"]
    assert len(_ids("имя Бога и сущая возможность", limit=1)) == 1


def test_match_rejects_invalid_limit() -> None:
    with pytest.raises(ValueError, match="limit must be at least 1"):
        match_concepts("ничто", CONCEPTS, limit=0)


def test_load_aliases_reads_rows(tmp_path: Path) -> None:
    path = tmp_path / "aliases.csv"
    path.write_text(
        "concept_id,alias\n"
        "concept:all-unity,всеединство\n"
        "concept:all-unity,единство всего\n"
        "concept:nothing,\n",
        encoding="utf-8",
    )

    assert load_aliases(path) == {
        "concept:all-unity": ("всеединство", "единство всего")
    }


class FakeSession:
    """Return queued record lists and capture every query."""

    def __init__(
        self,
        responses: list[list[dict[str, object]]],
        error: Exception | None = None,
    ) -> None:
        self.responses = list(responses)
        self.error = error
        self.calls: list[tuple[str, dict[str, object]]] = []

    def run(
        self, query: Query, **parameters: object
    ) -> list[dict[str, object]]:
        assert isinstance(query, Query)
        self.calls.append((query.text, parameters))
        if self.error is not None:
            raise self.error
        return self.responses.pop(0) if self.responses else []


class FakeClient:
    def __init__(
        self,
        responses: list[list[dict[str, object]]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.fake_session = FakeSession(responses or [], error)

    def retrieval_query(self, text: str) -> Query:
        return Query(text, timeout=7.0)

    @contextmanager
    def session(self) -> Iterator[FakeSession]:
        yield self.fake_session


def _concept_record(concept: PassageConcept) -> dict[str, object]:
    return {
        "id": concept.id,
        "canonical_label": concept.canonical_label,
        "concept_family": concept.concept_family,
        "label_en": concept.label_en,
        "label_ru": concept.label_ru,
        "label_de": concept.label_de,
    }


def _path_record(
    concept: PassageConcept, passage_id: str, confidence: float | None
) -> dict[str, object]:
    return {
        "concept": _concept_record(concept),
        "edge": {
            "id": f"relation:{passage_id}:discusses:{concept.id}",
            "from_id": passage_id,
            "to_id": concept.id,
            "review_status": "curated",
            "extraction_method": "assistant_proposed",
            "confidence": confidence,
        },
        "passage": {
            "id": passage_id,
            "text": "Fixture text.",
            "source_id": "source:test",
            "work_id": "work:test",
            "citation_label": passage_id,
            "language": "ru",
            "text_kind": "primary_quote",
            "review_status": "candidate",
            "is_verbatim": True,
            "is_editorial": False,
            "is_machine_generated": False,
        },
    }


def test_list_concepts_maps_records() -> None:
    client = FakeClient([[{"concept": _concept_record(c)} for c in CONCEPTS]])

    concepts = ConceptRetriever(client=client).list_concepts()

    assert concepts == CONCEPTS
    query, parameters = client.fake_session.calls[0]
    assert "concept.dataset = $dataset_id" in query
    assert parameters == {"dataset_id": DATASET_ID}


def test_passages_for_concepts_binds_parameters_and_orders_results() -> None:
    unity, beyond = CONCEPTS[0], CONCEPTS[1]
    client = FakeClient(
        [
            [
                _path_record(beyond, "passage:frank:x:leaf455", 0.95),
                _path_record(unity, "passage:cusanus:x:leaf019", 0.8),
                _path_record(unity, "passage:frank:x:leaf523", 0.85),
                _path_record(unity, "passage:frank:x:leaf282", None),
            ]
        ]
    )

    paths = ConceptRetriever(client=client).passages_for_concepts(
        ["concept:all-unity", "concept:god-beyond-being", "concept:all-unity"],
        per_concept_limit=3,
        filters=PassageSearchFilters(language=" ru ", is_verbatim=True),
        exclude_ids=["passage:frank:x:leaf282"],
    )

    assert [path.passage.id for path in paths] == [
        "passage:frank:x:leaf523",
        "passage:cusanus:x:leaf019",
        "passage:frank:x:leaf282",
        "passage:frank:x:leaf455",
    ]
    query, parameters = client.fake_session.calls[0]
    assert "edge.review_status IN $allowed_edge_statuses" in query
    assert "NOT related.id IN $exclude_ids" in query
    assert "[0..$per_concept_limit]" in query
    assert parameters["concept_ids"] == [
        "concept:all-unity",
        "concept:god-beyond-being",
    ]
    assert parameters["allowed_edge_statuses"] == ["reviewed", "curated"]
    assert parameters["exclude_ids"] == ["passage:frank:x:leaf282"]
    assert parameters["language"] == "ru"
    assert parameters["is_verbatim"] is True
    assert parameters["per_concept_limit"] == 3


def test_passages_for_concepts_skips_database_without_ids() -> None:
    client = FakeClient()

    assert ConceptRetriever(client=client).passages_for_concepts([]) == []
    assert client.fake_session.calls == []


def test_passages_for_concepts_rejects_invalid_limit() -> None:
    client = FakeClient()

    with pytest.raises(ValueError, match="per_concept_limit must be at least 1"):
        ConceptRetriever(client=client).passages_for_concepts(
            ["concept:nothing"], per_concept_limit=0
        )

    assert client.fake_session.calls == []


def test_retrieve_matches_concepts_then_fetches_passages() -> None:
    beyond = CONCEPTS[1]
    client = FakeClient(
        [
            [{"concept": _concept_record(c)} for c in CONCEPTS],
            [_path_record(beyond, "passage:frank:x:leaf455", 0.95)],
        ]
    )
    retriever = ConceptRetriever(client=client, aliases=ALIASES)

    result = retriever.retrieve(
        "Бог по ту сторону бытия, сверхсущее",
        exclude_ids=["passage:frank:x:leaf506"],
    )

    assert [m.concept.id for m in result.matches] == ["concept:god-beyond-being"]
    assert [p.passage.id for p in result.paths] == ["passage:frank:x:leaf455"]
    assert len(client.fake_session.calls) == 2
    assert client.fake_session.calls[1][1]["concept_ids"] == [
        "concept:god-beyond-being"
    ]


def test_retrieve_without_match_does_not_fetch_passages() -> None:
    client = FakeClient([[{"concept": _concept_record(c)} for c in CONCEPTS]])

    result = ConceptRetriever(client=client).retrieve("политика и экономика")

    assert result.matches == ()
    assert result.paths == ()
    assert len(client.fake_session.calls) == 1


def test_retrieve_rejects_blank_query_before_database_calls() -> None:
    client = FakeClient()

    with pytest.raises(ValueError, match="query_text must not be blank"):
        ConceptRetriever(client=client).retrieve("   ")

    assert client.fake_session.calls == []


def test_neo4j_errors_are_wrapped() -> None:
    error = Neo4jError("Database unavailable")
    client = FakeClient(error=error)

    with pytest.raises(
        RuntimeError, match="Unable to retrieve concept context from Neo4j"
    ) as captured:
        ConceptRetriever(client=client).list_concepts()

    assert captured.value.__cause__ is error

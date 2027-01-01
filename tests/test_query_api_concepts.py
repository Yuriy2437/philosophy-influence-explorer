"""Tests for concept context in the retrieval-only query endpoint."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from philosophy_influence_explorer.api.dependencies import (
    get_semantic_graph_retriever,
)
from philosophy_influence_explorer.api.routes import query as query_module
from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptMatch,
    ConceptPassagePath,
)
from philosophy_influence_explorer.retrieval.graph_context_retriever import (
    GraphContextEdge,
)
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageConcept,
)
from philosophy_influence_explorer.retrieval.semantic_graph_retriever import (
    SemanticGraphResult,
)


@dataclass(frozen=True)
class _Passage:
    id: str
    text: str
    source_id: str
    work_id: str
    citation_label: str
    language: str
    text_kind: str
    review_status: str
    is_verbatim: bool
    is_editorial: bool
    is_machine_generated: bool


CONCEPT = PassageConcept(
    id="concept:freedom",
    canonical_label="freedom",
    concept_family="test",
    label_en="freedom",
    label_ru="свобода",
    label_de="",
)


def _result() -> SemanticGraphResult:
    path = ConceptPassagePath(
        concept=CONCEPT,
        edge=GraphContextEdge(
            id="edge:1",
            from_id="passage:a",
            to_id=CONCEPT.id,
            review_status="curated",
            extraction_method="manual",
            confidence=None,
        ),
        passage=_Passage(  # type: ignore[arg-type]
            id="passage:a",
            text="Свобода есть ...",
            source_id="source:a",
            work_id="work:a",
            citation_label="Франк, лист 496",
            language="ru",
            text_kind="primary_quote",
            review_status="candidate",
            is_verbatim=True,
            is_editorial=False,
            is_machine_generated=False,
        ),
    )
    return SemanticGraphResult(
        semantic_passages=(),
        graph_context=(),
        concept_matches=(
            ConceptMatch(concept=CONCEPT, score=0.73, matched_stems=()),
        ),
        concept_context=(path,),
    )


class FakeRetriever:
    def __init__(self) -> None:
        self.kwargs: dict[str, object] = {}

    def retrieve(self, query: str, **kwargs: object) -> SemanticGraphResult:
        self.kwargs = kwargs
        return _result()


def _client(
    retriever: FakeRetriever, *, concepts_enabled: bool
) -> TestClient:
    app = FastAPI()
    app.state.concept_retriever = object() if concepts_enabled else None
    app.include_router(query_module.router, prefix="/api/v1")
    app.dependency_overrides[get_semantic_graph_retriever] = lambda: retriever
    return TestClient(app)


def test_concept_fields_are_absent_without_a_concept_retriever() -> None:
    retriever = FakeRetriever()

    response = _client(retriever, concepts_enabled=False).post(
        "/api/v1/query", json={"q": "свобода"}
    )

    assert response.status_code == 200
    body = response.json()
    assert not {"concept_path_count", "concept_matches", "concept_context"} & set(
        body
    )
    assert "concept_limit" not in retriever.kwargs
    assert "concept_passage_limit" not in retriever.kwargs


def test_concept_fields_are_returned_with_a_concept_retriever() -> None:
    retriever = FakeRetriever()

    response = _client(retriever, concepts_enabled=True).post(
        "/api/v1/query",
        json={"q": "свобода", "concept_limit": 3, "concept_passage_limit": 4},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["concept_path_count"] == 1
    assert body["concept_matches"][0]["concept"]["id"] == "concept:freedom"
    assert body["concept_matches"][0]["score"] == pytest.approx(0.73)
    path = body["concept_context"][0]
    assert path["passage"]["id"] == "passage:a"
    assert path["edge"]["review_status"] == "curated"
    assert path["passage"]["verification_status"] == "not_recorded"
    assert retriever.kwargs["concept_limit"] == 3
    assert retriever.kwargs["concept_passage_limit"] == 4


@pytest.mark.parametrize(
    "payload",
    [
        {"q": "свобода", "concept_limit": 0},
        {"q": "свобода", "concept_limit": 6},
        {"q": "свобода", "concept_passage_limit": 0},
        {"q": "свобода", "concept_passage_limit": 11},
    ],
)
def test_concept_limits_are_validated(payload: dict[str, object]) -> None:
    response = _client(FakeRetriever(), concepts_enabled=True).post(
        "/api/v1/query", json=payload
    )

    assert response.status_code == 422


def test_app_without_concept_state_means_concepts_are_disabled() -> None:
    app = FastAPI()
    app.include_router(query_module.router, prefix="/api/v1")
    app.dependency_overrides[get_semantic_graph_retriever] = (
        lambda: FakeRetriever()
    )

    response = TestClient(app).post("/api/v1/query", json={"q": "свобода"})

    assert response.status_code == 200
    assert "concept_matches" not in response.json()

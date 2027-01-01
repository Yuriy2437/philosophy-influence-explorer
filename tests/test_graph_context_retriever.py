"""Unit tests for bounded shared-concept graph context retrieval."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from neo4j import Query
from neo4j.exceptions import Neo4jError

from philosophy_influence_explorer.retrieval.graph_context_retriever import (
    GraphContextRetriever,
)
from philosophy_influence_explorer.retrieval.passage_indexer import DATASET_ID
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageSearchFilters,
)

_SEED_ID = "passage:hegel:wl:being:de"


class FakeSession:
    """Capture queries without pretending to execute Cypher."""

    def __init__(
        self,
        records: list[dict[str, object]],
        error: Exception | None = None,
    ) -> None:
        self.records = records
        self.error = error
        self.calls: list[tuple[str, dict[str, object]]] = []

    def run(
        self,
        query: Query,
        **parameters: object,
    ) -> list[dict[str, object]]:
        assert isinstance(query, Query)
        assert query.timeout == 7.0
        self.calls.append((query.text, parameters))
        if self.error is not None:
            raise self.error
        return self.records


class FakeClient:
    """Expose the client interface used by the retriever."""

    def __init__(
        self,
        records: list[dict[str, object]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.fake_session = FakeSession(
            records if records is not None else [],
            error,
        )

    def retrieval_query(self, text: str) -> Query:
        """Build a timed query for the fake session."""
        return Query(text, timeout=7.0)

    @contextmanager
    def session(self) -> Iterator[FakeSession]:
        yield self.fake_session


def _record(language: str = "en") -> dict[str, object]:
    related_id = f"passage:hegel:wl:being:{language}"
    concept_id = "concept:becoming"
    return {
        "seed_id": _SEED_ID,
        "concept": {
            "id": concept_id,
            "canonical_label": "becoming",
            "concept_family": "dialectic",
            "label_en": "becoming",
            "label_ru": "становление",
            "label_de": "Werden",
        },
        "seed_edge": {
            "id": "relation:passage:hegel:being:discusses:becoming",
            "from_id": _SEED_ID,
            "to_id": concept_id,
            "review_status": "reviewed",
            "extraction_method": "curated",
            "confidence": 1.0,
        },
        "related_edge": {
            "id": (
                f"relation:passage:hegel:being-{language}:"
                "discusses:becoming"
            ),
            "from_id": related_id,
            "to_id": concept_id,
            "review_status": "curated",
            "extraction_method": "editorial",
            "confidence": 1.0,
        },
        "passage": {
            "id": related_id,
            "text": "Editorial summary used as a unit-test fixture.",
            "source_id": "source:project-editorial",
            "work_id": "work:hegel:wissenschaft-der-logik",
            "citation_label": "Editorial summary of Being/Becoming",
            "language": language,
            "text_kind": "editorial_summary",
            "review_status": "curated",
            "is_verbatim": False,
            "is_editorial": True,
            "is_machine_generated": False,
        },
    }


def test_expand_maps_paths_and_preserves_edge_direction() -> None:
    client = FakeClient([_record("en"), _record("ru")])
    retriever = GraphContextRetriever(client=client)

    paths = retriever.expand([_SEED_ID])

    assert len(paths) == 2
    assert [path.passage.language for path in paths] == ["en", "ru"]
    assert paths[0].seed_id == _SEED_ID
    assert paths[0].concept.id == "concept:becoming"
    assert paths[0].seed_edge.from_id == _SEED_ID
    assert paths[0].seed_edge.to_id == paths[0].concept.id
    assert paths[0].related_edge.from_id == paths[0].passage.id
    assert paths[0].related_edge.to_id == paths[0].concept.id
    assert paths[0].seed_edge.review_status == "reviewed"
    assert paths[0].related_edge.review_status == "curated"
    assert paths[0].related_edge.relation_type == "DISCUSSES"
    assert paths[0].passage.text_kind == "editorial_summary"
    assert paths[0].passage.is_editorial is True
    assert paths[0].passage.is_verbatim is False
    assert not hasattr(paths[0].passage, "score")


def test_expand_binds_normalized_filters_and_seed_ids() -> None:
    client = FakeClient()
    retriever = GraphContextRetriever(client=client)

    retriever.expand(
        [f"  {_SEED_ID}  ", _SEED_ID],
        limit=3,
        filters=PassageSearchFilters(
            concept_family=" dialectic ",
            language=" ru ",
            is_verbatim=False,
            is_editorial=True,
        ),
    )

    assert len(client.fake_session.calls) == 1
    _, parameters = client.fake_session.calls[0]
    assert parameters == {
        "seed_ids": [_SEED_ID],
        "dataset_id": DATASET_ID,
        "allowed_edge_statuses": ["reviewed", "curated"],
        "language": "ru",
        "is_verbatim": False,
        "is_editorial": True,
        "concept_family": "dialectic",
        "per_concept_limit": 5,
    }


def test_expand_query_scopes_nodes_edges_and_filters() -> None:
    client = FakeClient()
    GraphContextRetriever(client=client).expand([_SEED_ID])

    query, parameters = client.fake_session.calls[0]

    for entity in ("seed", "concept", "related", "seed_edge", "related_edge"):
        assert f"{entity}.dataset = $dataset_id" in query

    for edge in ("seed_edge", "related_edge"):
        assert f"{edge}.id IS NOT NULL" in query
        assert f"{edge}.review_status IN $allowed_edge_statuses" in query

    assert "related.id <> seed.id" in query
    assert "related.language = $language" in query
    assert "related.is_verbatim = $is_verbatim" in query
    assert "related.is_editorial = $is_editorial" in query
    assert "concept.concept_family = $concept_family" in query
    assert "WITH DISTINCT seed, concept, seed_edge, related_edge, related" in query
    assert "LIMIT $limit" not in query
    assert "[0..$per_concept_limit]" in query
    assert query.index("ORDER BY") < query.index("collect(")
    assert parameters["language"] is None
    assert parameters["concept_family"] is None
    assert parameters["is_verbatim"] is None
    assert parameters["is_editorial"] is None
    assert parameters["per_concept_limit"] == 5
    assert "limit" not in parameters


def test_expand_returns_empty_when_database_has_no_paths() -> None:
    client = FakeClient()

    assert GraphContextRetriever(client=client).expand([_SEED_ID]) == []
    assert len(client.fake_session.calls) == 1


def test_expand_empty_seeds_does_not_contact_database() -> None:
    client = FakeClient()

    assert GraphContextRetriever(client=client).expand([]) == []
    assert client.fake_session.calls == []


@pytest.mark.parametrize(
    ("seed_ids", "limit", "message"),
    [
        ([_SEED_ID], 0, "limit must be at least 1"),
        (["   "], 3, "seed_ids must not contain blank IDs"),
        ([_SEED_ID, ""], 3, "seed_ids must not contain blank IDs"),
    ],
)
def test_expand_rejects_invalid_input_before_database_calls(
    seed_ids: list[str],
    limit: int,
    message: str,
) -> None:
    client = FakeClient()
    retriever = GraphContextRetriever(client=client)

    with pytest.raises(ValueError, match=message):
        retriever.expand(seed_ids, limit=limit)

    assert client.fake_session.calls == []


def test_expand_wraps_neo4j_errors() -> None:
    error = Neo4jError("Database unavailable")
    client = FakeClient(error=error)

    with pytest.raises(
        RuntimeError,
        match="Unable to retrieve graph context from Neo4j",
    ) as captured:
        GraphContextRetriever(client=client).expand([_SEED_ID])

    assert captured.value.__cause__ is error


def _path_record(
    seed_id: str,
    concept: str,
    related: str,
    confidence: float | None = 1.0,
) -> dict[str, object]:
    record = _record("en")
    concept_id = f"concept:{concept}"
    record["seed_id"] = seed_id
    record["concept"] = {**record["concept"], "id": concept_id}
    record["seed_edge"] = {
        **record["seed_edge"],
        "id": f"edge:{seed_id}:{concept}",
        "from_id": seed_id,
        "to_id": concept_id,
    }
    record["related_edge"] = {
        **record["related_edge"],
        "id": f"edge:{related}:{concept}",
        "from_id": related,
        "to_id": concept_id,
        "confidence": confidence,
    }
    record["passage"] = {**record["passage"], "id": related}
    return record


def _expand(records: list[dict[str, object]], seeds: list[str], **kwargs):
    client = FakeClient(records)
    return GraphContextRetriever(client=client).expand(seeds, **kwargs)


def test_expand_shares_limit_across_seeds_in_given_order() -> None:
    records = [
        _path_record("seed:b", "one", f"rel:b{i}") for i in range(6)
    ] + [_path_record("seed:a", "one", f"rel:a{i}") for i in range(6)]

    paths = _expand(records, ["seed:b", "seed:a"], limit=4)

    assert [path.seed_id for path in paths] == [
        "seed:b",
        "seed:a",
        "seed:b",
        "seed:a",
    ]


def test_expand_rotates_concepts_inside_one_seed() -> None:
    records = [
        _path_record("seed:a", "hub", f"rel:h{i}") for i in range(5)
    ] + [_path_record("seed:a", "rare", "rel:r0")]

    paths = _expand(records, ["seed:a"], limit=3)

    assert [path.concept.id for path in paths] == [
        "concept:hub",
        "concept:rare",
        "concept:hub",
    ]


def test_expand_returns_each_passage_once_and_lists_other_concepts() -> None:
    records = [
        _path_record("seed:a", "one", "rel:shared"),
        _path_record("seed:a", "two", "rel:shared"),
        _path_record("seed:a", "two", "rel:other"),
    ]

    paths = _expand(records, ["seed:a"], limit=10)

    assert [path.passage.id for path in paths] == ["rel:shared", "rel:other"]
    assert paths[0].concept.id == "concept:one"
    assert paths[0].also_via_concepts == ("concept:two",)
    assert paths[1].also_via_concepts == ()


def test_expand_prefers_higher_confidence_inside_a_concept() -> None:
    records = [
        _path_record("seed:a", "one", "rel:a", confidence=0.6),
        _path_record("seed:a", "one", "rel:b", confidence=0.9),
        _path_record("seed:a", "one", "rel:c", confidence=None),
    ]

    paths = _expand(records, ["seed:a"], limit=3)

    assert [path.passage.id for path in paths] == ["rel:b", "rel:a", "rel:c"]


def test_expand_passes_per_concept_limit_and_keeps_seed_order() -> None:
    client = FakeClient()

    GraphContextRetriever(client=client).expand(
        ["seed:b", "seed:a", "seed:b"],
        per_concept_limit=2,
    )

    _, parameters = client.fake_session.calls[0]
    assert parameters["seed_ids"] == ["seed:b", "seed:a"]
    assert parameters["per_concept_limit"] == 2


def test_expand_rejects_invalid_per_concept_limit() -> None:
    client = FakeClient()

    with pytest.raises(ValueError, match="per_concept_limit must be at least 1"):
        GraphContextRetriever(client=client).expand(
            [_SEED_ID], per_concept_limit=0
        )

    assert client.fake_session.calls == []


def test_expand_maps_passage_provenance_fields() -> None:
    record = _record("en")
    record["passage"] = {
        **record["passage"],
        "acquisition_method": "ocr",
        "prepared_by": "Yuriy",
        "verification_status": "unverified",
        "verification_reference": None,
    }

    paths = GraphContextRetriever(client=FakeClient([record])).expand(
        [_SEED_ID]
    )

    assert paths[0].passage.acquisition_method == "ocr"
    assert paths[0].passage.prepared_by == "Yuriy"
    assert paths[0].passage.verification_status == "unverified"
    assert paths[0].passage.verification_reference is None


def test_expand_alternates_same_author_and_other_author_paths() -> None:
    seed = "passage:cusanus:work:leaf001"
    records = [
        _path_record(seed, "one", f"passage:cusanus:work:leaf{i:03d}")
        for i in range(10, 16)
    ] + [
        _path_record(seed, "one", "passage:frank:work:leaf450"),
        _path_record(seed, "one", "passage:frank:work:leaf282"),
    ]

    paths = _expand(records, [seed], limit=4)

    authors = [path.passage.id.split(":")[1] for path in paths]
    assert authors == ["frank", "cusanus", "frank", "cusanus"]


def test_expand_query_groups_pool_by_author_group() -> None:
    client = FakeClient()

    GraphContextRetriever(client=client).expand([_SEED_ID])

    query, _ = client.fake_session.calls[0]
    assert "AS is_cross" in query
    assert "WITH seed, concept, is_cross," in query


def test_expand_query_never_returns_seed_passages() -> None:
    client = FakeClient()

    GraphContextRetriever(client=client).expand(["seed:a", "seed:b"])

    query, parameters = client.fake_session.calls[0]
    assert "AND NOT related.id IN $seed_ids" in query
    assert parameters["seed_ids"] == ["seed:a", "seed:b"]

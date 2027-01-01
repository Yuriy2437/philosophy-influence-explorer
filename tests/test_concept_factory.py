"""Tests for building the concept retriever from settings."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from neo4j import Query

from philosophy_influence_explorer.retrieval.concept_factory import (
    create_concept_retriever,
)
from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptRetriever,
)

CONCEPT_RECORDS = [
    {
        "concept": {
            "id": "concept:evil",
            "canonical_label": "evil",
            "concept_family": "test",
            "label_en": "evil",
            "label_ru": "зло",
            "label_de": "",
        }
    },
    {
        "concept": {
            "id": "concept:freedom",
            "canonical_label": "freedom",
            "concept_family": "test",
            "label_en": "freedom",
            "label_ru": "свобода",
            "label_de": "",
        }
    },
]


class FakeSession:
    def run(self, query: Query, **parameters: object) -> list[dict[str, object]]:
        return CONCEPT_RECORDS


class FakeClient:
    @contextmanager
    def session(self) -> Iterator[FakeSession]:
        yield FakeSession()

    def retrieval_query(self, cypher: str) -> Query:
        return Query(cypher)


class FakeProvider:
    model_info = SimpleNamespace(
        provider="ollama", model="bge-m3:567m", dimensions=2
    )

    def __init__(self) -> None:
        self.texts: list[str] = []

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        self.texts.extend(texts)
        return [(1.0, float(len(text))) for text in texts]

    def embed_query(self, text: str) -> tuple[float, ...]:
        return (1.0, 1.0)


def _settings(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "concept_retrieval_mode": "semantic",
        "concept_aliases_path": "",
        "concept_embedding_cache_path": "",
        "concept_min_semantic_score": 0.6,
        "concept_semantic_margin": 0.07,
        "embedding_batch_size": 2,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_off_mode_builds_nothing() -> None:
    assert (
        create_concept_retriever(
            _settings(concept_retrieval_mode="off"), FakeClient()  # type: ignore[arg-type]
        )
        is None
    )


def test_lexical_mode_reads_aliases(tmp_path: Path) -> None:
    aliases = tmp_path / "aliases.csv"
    aliases.write_text(
        "concept_id,alias\nconcept:freedom,свобода воли\n",
        encoding="utf-8",
    )

    retriever = create_concept_retriever(
        _settings(
            concept_retrieval_mode="lexical",
            concept_aliases_path=str(aliases),
        ),
        FakeClient(),  # type: ignore[arg-type]
    )

    assert isinstance(retriever, ConceptRetriever)
    assert retriever._aliases == {"concept:freedom": ("свобода воли",)}


def test_missing_aliases_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="aliases file not found"):
        create_concept_retriever(
            _settings(concept_aliases_path=str(tmp_path / "absent.csv")),
            FakeClient(),  # type: ignore[arg-type]
            provider=FakeProvider(),
        )


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown concept retrieval mode"):
        create_concept_retriever(
            _settings(concept_retrieval_mode="fuzzy"), FakeClient()  # type: ignore[arg-type]
        )


def test_semantic_mode_uses_and_persists_the_cache(tmp_path: Path) -> None:
    cache_path = tmp_path / "cache" / "concepts.json"
    first = FakeProvider()

    retriever = create_concept_retriever(
        _settings(concept_embedding_cache_path=str(cache_path)),
        FakeClient(),  # type: ignore[arg-type]
        provider=first,
    )

    assert isinstance(retriever, ConceptRetriever)
    assert sorted(first.texts) == ["evil", "freedom", "зло", "свобода"]
    assert retriever._min_semantic_score == 0.6
    assert retriever._semantic_margin == 0.07
    assert cache_path.exists()
    written = cache_path.stat().st_mtime_ns

    second = FakeProvider()
    create_concept_retriever(
        _settings(concept_embedding_cache_path=str(cache_path)),
        FakeClient(),  # type: ignore[arg-type]
        provider=second,
    )

    assert second.texts == []
    assert cache_path.stat().st_mtime_ns == written


def test_semantic_mode_without_a_cache_path_writes_nothing(
    tmp_path: Path,
) -> None:
    provider = FakeProvider()

    create_concept_retriever(
        _settings(), FakeClient(), provider=provider  # type: ignore[arg-type]
    )

    assert len(provider.texts) == 4
    assert list(tmp_path.iterdir()) == []

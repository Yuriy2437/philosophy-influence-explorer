"""Offline tests for the local-only guard of the corpus database script."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "local_corpus_db", ROOT / "scripts" / "corpus" / "local_corpus_db.py"
)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)

GOOD = {
    "neo4j_uri": "bolt://localhost:7688",
    "ollama_base_url": "http://localhost:11434",
    "embedding_provider": "ollama",
}


def _check(**overrides: str) -> None:
    module.validate_local_endpoints(**{**GOOD, **overrides})


def test_dedicated_local_setup_is_accepted() -> None:
    _check()
    _check(neo4j_uri="bolt://127.0.0.1:7688",
           ollama_base_url="http://127.0.0.1:11434")


@pytest.mark.parametrize(
    "overrides",
    [
        {"neo4j_uri": "neo4j+s://example.databases.neo4j.io"},
        {"neo4j_uri": "bolt://db.example.com:7688"},
        {"neo4j_uri": "bolt://localhost:7687"},
        {"neo4j_uri": "bolt://localhost"},
        {"embedding_provider": "gemini"},
        {"ollama_base_url": "http://192.168.1.20:11434"},
        {"ollama_base_url": "https://ollama.example.com"},
    ],
)
def test_non_local_or_development_endpoints_are_rejected(overrides: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        _check(**overrides)


def test_gemini_is_rejected_without_explicit_opt_in() -> None:
    with pytest.raises(ValueError, match="CORPUS_ALLOW_EXTERNAL_EMBEDDINGS"):
        _check(embedding_provider="gemini")


def test_gemini_is_accepted_with_explicit_opt_in() -> None:
    _check(embedding_provider="gemini", allow_external_embeddings="gemini")


def test_other_external_provider_is_rejected_even_with_opt_in() -> None:
    with pytest.raises(ValueError):
        _check(embedding_provider="openai", allow_external_embeddings="gemini")


def test_wrong_opt_in_value_does_not_enable_gemini() -> None:
    with pytest.raises(ValueError):
        _check(embedding_provider="gemini", allow_external_embeddings="yes")


def test_gemini_opt_in_does_not_relax_neo4j_port() -> None:
    with pytest.raises(ValueError, match="7688"):
        _check(
            neo4j_uri="bolt://localhost:7687",
            embedding_provider="gemini",
            allow_external_embeddings="gemini",
        )

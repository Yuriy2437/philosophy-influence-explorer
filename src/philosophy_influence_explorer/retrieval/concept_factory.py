"""Build the optional concept retriever from application settings."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from philosophy_influence_explorer.embeddings.factory import (
    create_embedding_provider,
)
from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient
from philosophy_influence_explorer.retrieval.concept_embedding_cache import (
    load_cache,
    save_cache,
)
from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptRetriever,
    load_aliases,
)

if TYPE_CHECKING:
    from philosophy_influence_explorer.config import Settings


def create_concept_retriever(
    settings: Settings,
    client: Neo4jClient,
    *,
    provider: object | None = None,
) -> ConceptRetriever | None:
    """Return a ready concept retriever, or None when the feature is off.

    Semantic mode embeds concept labels once. Vectors already present in the
    cache file are reused, and the file is rewritten only when it gained new
    vectors, so a restart with unchanged labels does not call the provider.
    """
    mode = settings.concept_retrieval_mode

    if mode == "off":
        return None

    aliases = _read_aliases(settings.concept_aliases_path)

    if mode == "lexical":
        return ConceptRetriever(
            client=client,
            aliases=aliases,
            match_mode="lexical",
        )

    if mode != "semantic":
        raise ValueError(f"Unknown concept retrieval mode: {mode!r}.")

    if provider is None:
        provider = create_embedding_provider(settings)

    raw_path = settings.concept_embedding_cache_path.strip()
    cache_path = Path(raw_path) if raw_path else None
    cache = load_cache(cache_path, provider)  # type: ignore[arg-type]
    known_texts = len(cache)

    retriever = ConceptRetriever(
        client=client,
        aliases=aliases,
        provider=provider,  # type: ignore[arg-type]
        match_mode="semantic",
        min_semantic_score=settings.concept_min_semantic_score,
        semantic_margin=settings.concept_semantic_margin,
        embedding_batch_size=settings.embedding_batch_size,
        embedding_cache=cache,
    )
    retriever.prepare()

    if len(cache) != known_texts:
        save_cache(cache_path, provider, cache)  # type: ignore[arg-type]

    return retriever


def _read_aliases(raw_path: str) -> dict[str, tuple[str, ...]] | None:
    path_text = raw_path.strip()

    if not path_text:
        return None

    path = Path(path_text)

    if not path.is_file():
        raise FileNotFoundError(f"Concept aliases file not found: {path}")

    return load_aliases(path)

"""Seed and embed the full-text corpus in a dedicated local Neo4j database.

Neo4j must be the dedicated local corpus database. Embeddings come from a local
Ollama server by default. The Gemini provider sends corpus text to Google and is
accepted only with the explicit opt-in CORPUS_ALLOW_EXTERNAL_EMBEDDINGS=gemini.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
CORPUS_BOLT_PORT = 7688
EXTERNAL_EMBEDDINGS_ENV = "CORPUS_ALLOW_EXTERNAL_EMBEDDINGS"


def validate_local_endpoints(
    *,
    neo4j_uri: str,
    ollama_base_url: str,
    embedding_provider: str,
    allow_external_embeddings: str = "",
) -> None:
    """Reject any endpoint that is not the dedicated local corpus setup."""
    neo4j = urlparse(neo4j_uri)
    if neo4j.scheme not in {"bolt", "neo4j"}:
        raise ValueError("NEO4J_URI must use the unencrypted local bolt or neo4j scheme.")
    if neo4j.hostname not in LOCAL_HOSTS:
        raise ValueError("NEO4J_URI must point to localhost.")
    if neo4j.port != CORPUS_BOLT_PORT:
        raise ValueError(f"NEO4J_URI must use the dedicated corpus port {CORPUS_BOLT_PORT}.")
    if embedding_provider == "ollama":
        if urlparse(ollama_base_url).hostname not in LOCAL_HOSTS:
            raise ValueError("OLLAMA_BASE_URL must point to localhost.")
        return
    if embedding_provider == "gemini" and allow_external_embeddings == "gemini":
        return
    raise ValueError(
        "EMBEDDING_PROVIDER must be ollama for the local corpus unless "
        f"{EXTERNAL_EMBEDDINGS_ENV}=gemini is set; gemini sends corpus text to Google."
    )


def load_settings():
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from philosophy_influence_explorer.config import Settings

    settings = Settings()
    validate_local_endpoints(
        neo4j_uri=settings.neo4j_uri,
        ollama_base_url=settings.ollama_base_url,
        embedding_provider=settings.embedding_provider,
        allow_external_embeddings=os.environ.get(EXTERNAL_EMBEDDINGS_ENV, ""),
    )
    return settings


def summary(settings) -> dict:
    return {
        "neo4j_uri": settings.neo4j_uri,
        "neo4j_database": settings.neo4j_database,
        "embedding_provider": settings.embedding_provider,
        "ollama_base_url": settings.ollama_base_url,
        "embedding_model": settings.embedding_model,
        "embedding_dimensions": settings.embedding_dimensions,
        "embedding_batch_size": settings.embedding_batch_size,
        "embedding_timeout_seconds": settings.embedding_timeout_seconds,
    }


def command_check(args: argparse.Namespace) -> dict:
    from philosophy_influence_explorer.embeddings.factory import create_embedding_provider
    from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient

    settings = load_settings()
    result = {"endpoints": summary(settings), "neo4j_reachable": False, "embedding_ok": False}
    client = Neo4jClient(settings)
    try:
        client.verify_connectivity()
        result["neo4j_reachable"] = True
    finally:
        client.close()
    vector = create_embedding_provider(settings).embed_query("тест")
    result["embedding_ok"] = len(vector) == settings.embedding_dimensions
    result["embedding_length"] = len(vector)
    return result


def command_seed(args: argparse.Namespace) -> dict:
    from neo4j import GraphDatabase

    from philosophy_influence_explorer.ingestion.curated_seed import (
        reset_curated_corpus,
        seed_curated_corpus,
    )

    settings = load_settings()
    corpus_dir = args.corpus_dir.resolve()
    if REPO_ROOT in corpus_dir.parents:
        raise ValueError("The full-text corpus directory must be outside the Git repository.")
    driver = GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_username, settings.neo4j_password.get_secret_value()),
    )
    try:
        driver.verify_connectivity()
        if args.reset:
            reset_curated_corpus(driver=driver, database=settings.neo4j_database)
        counts = seed_curated_corpus(
            driver=driver, database=settings.neo4j_database, corpus_dir=corpus_dir
        )
    finally:
        driver.close()
    return {"seeded": counts, "endpoints": summary(settings)}


def command_index(args: argparse.Namespace) -> dict:
    from philosophy_influence_explorer.embeddings.factory import create_embedding_provider
    from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient
    from philosophy_influence_explorer.retrieval.passage_indexer import (
        index_curated_passage_embeddings,
    )

    settings = load_settings()
    client = Neo4jClient(settings)
    provider = create_embedding_provider(settings)
    try:
        client.verify_connectivity()
        result = index_curated_passage_embeddings(
            client=client,
            provider=provider,
            batch_size=settings.embedding_batch_size,
            force=args.force,
        )
    finally:
        client.close()
    info = provider.model_info
    return {
        "eligible": result.eligible,
        "indexed": result.indexed,
        "provider": info.provider,
        "model": info.model,
        "dimensions": info.dimensions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Verify local Neo4j and the embedding provider").set_defaults(
        run=command_check
    )
    seed = sub.add_parser("seed", help="Seed an exported CSV corpus into the local database")
    seed.add_argument("--corpus-dir", type=Path, required=True)
    seed.add_argument("--reset", action="store_true")
    seed.set_defaults(run=command_seed)
    index = sub.add_parser("index", help="Embed passages with the configured provider")
    index.add_argument("--force", action="store_true")
    index.set_defaults(run=command_index)
    args = parser.parse_args()
    print(json.dumps(args.run(args), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

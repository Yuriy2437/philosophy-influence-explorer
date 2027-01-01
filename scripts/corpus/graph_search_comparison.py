"""Read-only comparison: semantic search alone vs. semantic search plus graph context.

For each query the script embeds the text with the local Ollama provider, runs
SemanticGraphRetriever against the local corpus Neo4j, and writes identifiers and
citations (no passage text) to a CSV. Nothing is written to the database.
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path
from urllib.parse import urlparse

from philosophy_influence_explorer.config import Settings
from philosophy_influence_explorer.embeddings.factory import (
    create_embedding_provider,
)
from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient
from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptRetriever,
    load_aliases,
)
from philosophy_influence_explorer.retrieval.graph_context_retriever import (
    GraphContextRetriever,
)
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageRetriever,
    PassageSearchFilters,
)
from philosophy_influence_explorer.retrieval.semantic_graph_retriever import (
    SemanticGraphRetriever,
)

LOCAL_PORT = 7688
QUERIES = (
    "Совпадение противоположностей: Бог выше противоположностей",
    "Не-иное: Бог как то, что не иное по отношению к чему-либо",
    "Ученое незнание: знание о своем незнании",
    "Как познать непостижимое как таковое",
    "Ничто и небытие в Боге",
    "Единство всего: все содержится в едином",
    "Бог по ту сторону бытия, сверхсущее",
    "Возможность-бытие: возможность и действительность в Боге",
)
FIELDS = (
    "query", "kind", "rank", "passage_id", "citation_label", "score",
    "concept_id", "seed_id", "language", "text_kind", "review_status",
    "cross_author", "also_via",
)


def author(passage_id: str) -> str:
    return passage_id.split(":")[1]


def _model_key(provider: object) -> dict[str, object]:
    info = provider.model_info  # type: ignore[attr-defined]
    return {
        "provider": info.provider,
        "model": info.model,
        "dimensions": info.dimensions,
    }


def load_cache(path: Path | None, provider: object) -> dict[str, list[float]]:
    """Read cached concept embeddings made by the same model, else empty."""
    if path is None or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("model") != _model_key(provider):
        return {}
    return {str(k): list(v) for k, v in data.get("vectors", {}).items()}


def save_cache(
    path: Path | None, provider: object, cache: dict[str, list[float]]
) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"model": _model_key(provider), "vectors": cache},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--graph-limit", type=int, default=30)
    parser.add_argument("--language", default="ru")
    parser.add_argument(
        "--min-leaf-chars",
        type=int,
        default=100,
        help=(
            "Skip OCR page passages shorter than this many characters "
            "(title pages, dedications); 0 disables the filter."
        ),
    )
    parser.add_argument(
        "--queries-file",
        type=Path,
        default=None,
        help="UTF-8 file with one query per line; '#' lines are ignored.",
    )
    parser.add_argument(
        "--concept-first",
        action="store_true",
        help="Also fetch passages of concepts named in the query.",
    )
    parser.add_argument(
        "--concept-matcher",
        choices=("lexical", "semantic"),
        default="lexical",
        help="Match concepts by word stems (lexical) or by embeddings (semantic).",
    )
    parser.add_argument(
        "--concept-min-score",
        type=float,
        default=0.55,
        help="Semantic matcher: minimum cosine similarity to keep a concept.",
    )
    parser.add_argument(
        "--concept-margin",
        type=float,
        default=0.05,
        help="Semantic matcher: keep concepts within this margin of the best.",
    )
    parser.add_argument(
        "--concept-cache",
        type=Path,
        default=None,
        help="JSON file that keeps concept text embeddings between runs.",
    )
    parser.add_argument(
        "--aliases",
        type=Path,
        default=Path("data/corpus/concept_aliases.csv"),
    )
    parser.add_argument(
        "--verbatim-only",
        action="store_true",
        help="Exclude editorial and bibliographic texts from search and graph.",
    )
    args = parser.parse_args()

    settings = Settings()
    uri = urlparse(settings.neo4j_uri)
    if uri.hostname not in {"localhost", "127.0.0.1"} or uri.port != LOCAL_PORT:
        raise SystemExit(
            f"Refusing to run: unexpected Neo4j URI {settings.neo4j_uri!r}."
        )
    ollama = urlparse(settings.ollama_base_url)
    if settings.embedding_provider != "ollama" or ollama.hostname not in {
        "localhost",
        "127.0.0.1",
    }:
        raise SystemExit("Refusing to run: embeddings must come from local Ollama.")

    queries = QUERIES
    if args.queries_file is not None:
        queries = tuple(
            line.strip()
            for line in args.queries_file.read_text(
                encoding="utf-8-sig"
            ).splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        )
        if not queries:
            raise SystemExit("Refusing to run: the queries file is empty.")

    filters = PassageSearchFilters(
        language=args.language,
        is_verbatim=True if args.verbatim_only else None,
        min_leaf_chars=args.min_leaf_chars,
    )
    client = Neo4jClient(settings)
    rows: list[dict[str, object]] = []
    try:
        client.verify_connectivity()
        provider = create_embedding_provider(settings)
        cache = load_cache(args.concept_cache, provider)
        retriever = SemanticGraphRetriever(
            passage_retriever=PassageRetriever(
                client=client, provider=provider
            ),
            graph_context_retriever=GraphContextRetriever(client=client),
        )
        concept_retriever = (
            ConceptRetriever(
                client=client,
                aliases=load_aliases(args.aliases),
                provider=provider,
                match_mode=args.concept_matcher,
                min_semantic_score=args.concept_min_score,
                semantic_margin=args.concept_margin,
                embedding_batch_size=getattr(
                    settings, "embedding_batch_size", 16
                ),
                embedding_cache=cache,
            )
            if args.concept_first
            else None
        )
        if concept_retriever is not None and args.concept_matcher == "semantic":
            print(
                "Embedding concept texts (the first run can take minutes)...",
                flush=True,
            )
            started = time.monotonic()
            count = concept_retriever.prepare()
            save_cache(args.concept_cache, provider, cache)
            print(
                f"Embedded {count} concept texts in "
                f"{time.monotonic() - started:.1f} s",
                flush=True,
            )
        for query in queries:
            result = retriever.retrieve(
                query,
                limit=args.limit,
                graph_limit=args.graph_limit,
                filters=filters,
            )
            semantic_ids = [p.id for p in result.semantic_passages]
            for rank, p in enumerate(result.semantic_passages, 1):
                rows.append({
                    "query": query, "kind": "semantic", "rank": rank,
                    "passage_id": p.id,
                    "citation_label": getattr(p, "citation_label", ""),
                    "score": round(getattr(p, "score", 0.0), 4),
                    "language": getattr(p, "language", ""),
                    "text_kind": getattr(p, "text_kind", ""),
                    "review_status": getattr(p, "review_status", ""),
                })
            new_ids = set()
            cross = 0
            for rank, path in enumerate(result.graph_context, 1):
                is_cross = author(path.seed_id) != author(path.passage.id)
                cross += is_cross
                if path.passage.id not in semantic_ids:
                    new_ids.add(path.passage.id)
                rows.append({
                    "query": query, "kind": "graph", "rank": rank,
                    "passage_id": path.passage.id,
                    "citation_label": path.passage.citation_label,
                    "concept_id": path.concept.id, "seed_id": path.seed_id,
                    "language": path.passage.language,
                    "text_kind": path.passage.text_kind,
                    "review_status": path.passage.review_status,
                    "cross_author": is_cross,
                    "also_via": ";".join(path.also_via_concepts),
                })
            concept_summary = ""
            if concept_retriever is not None:
                found = concept_retriever.retrieve(
                    query, filters=filters, exclude_ids=semantic_ids
                )
                scores = {m.concept.id: m.score for m in found.matches}
                graph_ids = {p.passage.id for p in result.graph_context}
                new_vs_graph = 0
                for rank, cpath in enumerate(found.paths, 1):
                    new_vs_graph += cpath.passage.id not in graph_ids
                    rows.append({
                        "query": query, "kind": "concept", "rank": rank,
                        "passage_id": cpath.passage.id,
                        "citation_label": cpath.passage.citation_label,
                        "score": scores[cpath.concept.id],
                        "concept_id": cpath.concept.id,
                        "language": cpath.passage.language,
                        "text_kind": cpath.passage.text_kind,
                        "review_status": cpath.passage.review_status,
                    })
                names = [
                    f"{m.concept.id.split(':', 1)[1]}:{m.score}"
                    f"({'/'.join(m.matched_stems)})"
                    for m in found.matches
                ]
                concept_summary = (
                    f" concepts={names} concept_paths={len(found.paths)} "
                    f"concept_new_vs_graph={new_vs_graph}"
                )
                if args.concept_matcher == "semantic":
                    top = [
                        f"{m.concept.id.split(':', 1)[1]}:{m.score}"
                        for m in concept_retriever.rank_concepts(query)
                    ]
                    concept_summary += f" top3={top}"
            print(
                f"{query[:50]!r}: semantic={len(semantic_ids)} "
                f"graph_paths={len(result.graph_context)} "
                f"new_passages={len(new_ids)} cross_author={cross}"
                f"{concept_summary}"
            )
    finally:
        client.close()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, restval="")
        writer.writeheader()
        writer.writerows(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

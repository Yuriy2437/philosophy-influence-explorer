"""Read-only probe: expand accepted review-sheet passages through DISCUSSES edges.

Reads the review sheet, takes passages with decision=accept as seeds, and calls
GraphContextRetriever.expand against the local corpus Neo4j. Writes nothing to
the database. The output CSV contains citations and IDs only, no passage text.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

from philosophy_influence_explorer.config import Settings
from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient
from philosophy_influence_explorer.retrieval.graph_context_retriever import (
    GraphContextRetriever,
)

LOCAL_PORT = 7688


def passage_id(relation_id: str) -> str:
    return relation_id.replace("relation:", "passage:", 1).rsplit(":discusses:", 1)[0]


def author(pid: str) -> str:
    return pid.split(":")[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sheet", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()

    settings = Settings()
    parsed = urlparse(settings.neo4j_uri)
    if parsed.hostname not in {"localhost", "127.0.0.1"} or parsed.port != LOCAL_PORT:
        raise SystemExit(f"Refusing to run: unexpected Neo4j URI {settings.neo4j_uri!r}.")

    with args.sheet.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    seeds = sorted({passage_id(r["relation_id"]) for r in rows if r["decision"] == "accept"})

    client = Neo4jClient(settings)
    try:
        client.verify_connectivity()
        paths = GraphContextRetriever(client=client).expand(seeds, limit=args.limit)
    finally:
        client.close()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["seed_id", "concept_id", "related_id", "related_citation",
             "seed_edge_status", "related_edge_status", "related_text_kind",
             "related_review_status", "cross_author"]
        )
        for p in paths:
            writer.writerow(
                [p.seed_id, p.concept.id, p.passage.id, p.passage.citation_label,
                 p.seed_edge.review_status, p.related_edge.review_status,
                 p.passage.text_kind, p.passage.review_status,
                 author(p.seed_id) != author(p.passage.id)]
            )

    cross = Counter(p.concept.id for p in paths if author(p.seed_id) != author(p.passage.id))
    print(f"seeds={len(seeds)} paths={len(paths)} cross_author={sum(cross.values())}")
    for concept, count in sorted(cross.items()):
        print(f"  {concept}: {count}")
    return 0 if len(paths) < args.limit else 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Two-phase local embeddings: export -> embed (Ollama only) -> import (Neo4j only).

Nothing leaves localhost. Run each step with only the needed service running.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from neo4j import GraphDatabase

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
PROVIDER = "ollama"
INDEX_NAME = "passage_embedding_index"


def settings() -> dict:
    return {
        "uri": os.environ.get("NEO4J_URI", "bolt://localhost:7688"),
        "user": os.environ.get("NEO4J_USERNAME", "neo4j"),
        "database": os.environ.get("NEO4J_DATABASE", "neo4j"),
        "password": os.environ.get("CORPUS_NEO4J_PASSWORD")
        or os.environ.get("NEO4J_PASSWORD", ""),
        "ollama": os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
        "model": os.environ.get("EMBEDDING_MODEL", "bge-m3:567m"),
        "dims": int(os.environ.get("EMBEDDING_DIMENSIONS", "1024")),
        "timeout": float(os.environ.get("EMBEDDING_TIMEOUT_SECONDS", "300")),
    }


def require_local(cfg: dict) -> None:
    for key in ("uri", "ollama"):
        host = urlparse(cfg[key]).hostname
        if host not in LOCAL_HOSTS:
            raise SystemExit(f"{key} must point to localhost, got {host!r}.")
    if cfg["model"] != "bge-m3:567m" or cfg["dims"] != 1024:
        raise SystemExit("Expected bge-m3:567m with 1024 dimensions.")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def cmd_export(args: argparse.Namespace, cfg: dict) -> dict:
    out = Path(args.dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "passages.jsonl"
    if target.exists() and not args.overwrite:
        raise SystemExit(f"{target} exists; use --overwrite to replace it.")
    query = "MATCH (p:Passage) WHERE p.text IS NOT NULL RETURN p.id AS id, p.text AS text ORDER BY id"
    with GraphDatabase.driver(cfg["uri"], auth=(cfg["user"], cfg["password"])) as driver:
        with driver.session(database=cfg["database"]) as session:
            rows = [r.data() for r in session.run(query)]
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            row["text_sha256"] = sha(row["text"])
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"exported": len(rows), "file": str(target)}


def embed_one(client: httpx.Client, cfg: dict, text: str) -> list[float]:
    response = client.post(
        cfg["ollama"].rstrip("/") + "/api/embed",
        json={"model": cfg["model"], "input": [text]},
    )
    response.raise_for_status()
    vectors = response.json().get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != 1:
        raise RuntimeError("Unexpected number of embeddings from Ollama.")
    vector = vectors[0]
    if len(vector) != cfg["dims"] or not all(isinstance(v, (int, float)) for v in vector):
        raise RuntimeError(f"Bad vector: length {len(vector)}, expected {cfg['dims']}.")
    return vector


def cmd_embed(args: argparse.Namespace, cfg: dict) -> dict:
    out = Path(args.dir)
    passages = read_jsonl(out / "passages.jsonl")
    if not passages:
        raise SystemExit("passages.jsonl is empty or missing; run export first.")
    vectors_path = out / "vectors.jsonl"
    done = {row["id"] for row in read_jsonl(vectors_path)}
    todo = [p for p in passages if p["id"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    started = time.time()
    written = 0
    with httpx.Client(timeout=cfg["timeout"]) as client, vectors_path.open(
        "a", encoding="utf-8", newline="\n"
    ) as handle:
        for passage in todo:
            vector = embed_one(client, cfg, passage["text"])
            record = {
                "id": passage["id"],
                "text_sha256": passage["text_sha256"],
                "embedding_provider": PROVIDER,
                "embedding_model": cfg["model"],
                "embedding_dimensions": cfg["dims"],
                "vector": vector,
            }
            handle.write(json.dumps(record) + "\n")
            handle.flush()
            written += 1
            if written % 5 == 0 or written == len(todo):
                rate = written / max(time.time() - started, 1) * 60
                print(
                    f"{len(done) + written}/{len(passages)} done, {rate:.1f}/min",
                    file=sys.stderr,
                    flush=True,
                )
    return {"embedded_now": written, "total_done": len(done) + written, "total": len(passages)}


IMPORT_QUERY = """
UNWIND $rows AS row
MATCH (p:Passage {id: row.id})
WHERE p.text IS NOT NULL
SET p.embedding = row.vector,
    p.embedding_provider = row.embedding_provider,
    p.embedding_model = row.embedding_model,
    p.embedding_dimensions = row.embedding_dimensions
RETURN count(p) AS updated
"""


def cmd_import(args: argparse.Namespace, cfg: dict) -> dict:
    out = Path(args.dir)
    passages = {p["id"]: p["text_sha256"] for p in read_jsonl(out / "passages.jsonl")}
    vectors = read_jsonl(out / "vectors.jsonl")
    rows, skipped = [], 0
    for record in vectors:
        valid = (
            passages.get(record["id"]) == record["text_sha256"]
            and record["embedding_provider"] == PROVIDER
            and record["embedding_model"] == cfg["model"]
            and record["embedding_dimensions"] == cfg["dims"]
            and len(record["vector"]) == cfg["dims"]
        )
        if valid:
            rows.append(record)
        else:
            skipped += 1
    if args.dry_run:
        return {"would_import": len(rows), "skipped_invalid": skipped, "dry_run": True}
    index_query = (
        f"CREATE VECTOR INDEX {INDEX_NAME} IF NOT EXISTS FOR (p:Passage) ON (p.embedding) "
        "OPTIONS {indexConfig: {`vector.dimensions`: $dimensions, "
        "`vector.similarity_function`: 'cosine'}}"
    )
    updated = 0
    with GraphDatabase.driver(cfg["uri"], auth=(cfg["user"], cfg["password"])) as driver:
        with driver.session(database=cfg["database"]) as session:
            session.run(index_query, dimensions=cfg["dims"]).consume()
            for start in range(0, len(rows), 50):
                batch = rows[start : start + 50]
                result = session.run(IMPORT_QUERY, rows=batch).single()
                updated += result["updated"]
    return {"imported": updated, "skipped_invalid": skipped}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", required=True, help="Working directory for JSONL files.")
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export", help="Neo4j only: save passage texts to JSONL.")
    export.add_argument("--overwrite", action="store_true")
    export.set_defaults(run=cmd_export)
    embed = sub.add_parser("embed", help="Ollama only: write vectors to JSONL.")
    embed.add_argument("--limit", type=int, default=0, help="Embed at most N passages.")
    embed.set_defaults(run=cmd_embed)
    imp = sub.add_parser("import", help="Neo4j only: write vectors into Passage nodes.")
    imp.add_argument("--dry-run", action="store_true")
    imp.set_defaults(run=cmd_import)
    args = parser.parse_args()
    cfg = settings()
    require_local(cfg)
    print(json.dumps(args.run(args, cfg), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

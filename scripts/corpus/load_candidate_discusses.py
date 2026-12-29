"""Load candidate DISCUSSES edges for Cusanus and Frank into the local corpus database.

Commands:
  validate  Offline only. Validates the CSV files; no database access.
  check     Read-only. Reports which passages and concepts exist in the local database.
  apply     Writes the candidate edges (and any missing candidate concepts). Needs --yes.
  remove    Deletes only the edges (and orphaned concepts) of one batch. Needs --yes.

Database access is limited to the dedicated local corpus database (see
local_corpus_db.validate_local_endpoints). Every edge is written with
review_status=candidate. Graph expansion traverses only reviewed/curated edges,
so these edges do not change retrieval until a reviewer promotes them.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(REPO_ROOT / "src"))

from philosophy_influence_explorer.ingestion.models import (  # noqa: E402
    ConceptRecord,
    RelationRecord,
    RelationType,
    ReviewStatus,
)

DEFAULT_RELATIONS = (
    REPO_ROOT / "data" / "corpus" / "discusses-candidates-cusanus-frank-2026-12-24.csv"
)
DEFAULT_CONCEPTS = REPO_ROOT / "data" / "curated" / "concepts.csv"
DEFAULT_BATCH_ID = "cusanus-frank-2026-12-24"


def load_records(path: Path, model_type: type) -> list[Any]:
    """Read a UTF-8 CSV file and validate every row with a Pydantic model."""
    if not path.exists():
        raise ValueError(f"File does not exist: {path}")
    records = []
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        for row_number, row in enumerate(reader, start=2):
            try:
                records.append(model_type.model_validate(row))
            except ValueError as error:
                raise ValueError(f"{path.name}, row {row_number}: {error}") from error
    return records


def validate_batch(
    relations: list[RelationRecord],
    concepts: list[ConceptRecord],
) -> dict[str, int]:
    """Check that a batch only contains well-formed candidate DISCUSSES edges."""
    concept_ids = {concept.id for concept in concepts}
    problems: list[str] = []
    seen_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()

    for relation in relations:
        if relation.id in seen_ids:
            problems.append(f"duplicate relation id: {relation.id}")
        seen_ids.add(relation.id)

        pair = (relation.from_id, relation.to_id)
        if pair in seen_pairs:
            problems.append(f"duplicate passage-concept pair: {pair[0]} -> {pair[1]}")
        seen_pairs.add(pair)

        if relation.relation_type is not RelationType.DISCUSSES:
            problems.append(f"{relation.id}: only DISCUSSES is allowed")
        if relation.review_status is not ReviewStatus.CANDIDATE:
            problems.append(f"{relation.id}: review_status must be candidate")
        if not relation.from_id.startswith("passage:"):
            problems.append(f"{relation.id}: from_id must be a passage")
        if relation.to_id not in concept_ids:
            problems.append(f"{relation.id}: unknown concept {relation.to_id}")

        try:
            properties = relation.properties
        except ValueError as error:
            problems.append(f"{relation.id}: {error}")
            continue
        if properties.get("review_status", "candidate") != "candidate":
            problems.append(f"{relation.id}: properties.review_status must be candidate")
        confidence = properties.get("confidence")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0 <= confidence <= 1
        ):
            problems.append(f"{relation.id}: confidence must be a number from 0 to 1")
        if not properties.get("extraction_method"):
            problems.append(f"{relation.id}: extraction_method is required")

    if problems:
        shown = "\n".join(problems[:20])
        extra = f"\n... and {len(problems) - 20} more" if len(problems) > 20 else ""
        raise ValueError(f"Invalid candidate batch:\n{shown}{extra}")

    return {
        "relations": len(relations),
        "passages": len({relation.from_id for relation in relations}),
        "concepts_used": len({relation.to_id for relation in relations}),
    }


def concepts_used(
    relations: list[RelationRecord],
    concepts: list[ConceptRecord],
) -> list[ConceptRecord]:
    used = {relation.to_id for relation in relations}
    return [concept for concept in concepts if concept.id in used]


def check_database(driver: Any, database: str, dataset_id: str, relations, concepts) -> dict:
    """Read-only comparison of the batch with the local database."""
    passage_ids = sorted({relation.from_id for relation in relations})
    concept_ids = sorted({relation.to_id for relation in relations})
    relation_ids = [relation.id for relation in relations]

    with driver.session(database=database) as session:
        found_passages = {
            row["id"]
            for row in session.run(
                "MATCH (p:Passage) WHERE p.id IN $ids AND p.dataset = $dataset_id "
                "RETURN p.id AS id",
                ids=passage_ids,
                dataset_id=dataset_id,
            )
        }
        found_concepts = {
            row["id"]
            for row in session.run(
                "MATCH (c:Concept) WHERE c.id IN $ids RETURN c.id AS id",
                ids=concept_ids,
            )
        }
        existing_edges = session.run(
            "MATCH ()-[e:DISCUSSES]->() WHERE e.id IN $ids RETURN count(e) AS n",
            ids=relation_ids,
        ).single()["n"]

    return {
        "passages_expected": len(passage_ids),
        "passages_found": len(found_passages),
        "passages_missing": sorted(set(passage_ids) - found_passages),
        "concepts_expected": len(concept_ids),
        "concepts_found": len(found_concepts),
        "concepts_to_create": sorted(set(concept_ids) - found_concepts),
        "edges_already_present": existing_edges,
    }


def apply_batch(
    driver: Any,
    database: str,
    dataset_id: str,
    batch_id: str,
    relations: list[RelationRecord],
    concepts: list[ConceptRecord],
) -> dict[str, int]:
    """Write the batch in one transaction; any problem rolls everything back."""
    report = check_database(driver, database, dataset_id, relations, concepts)
    if report["passages_missing"]:
        raise RuntimeError(
            f"{len(report['passages_missing'])} passage(s) are missing in the database; "
            f"first: {report['passages_missing'][0]}. Nothing was written."
        )

    missing_ids = set(report["concepts_to_create"])
    concept_rows = [
        concept.model_dump(mode="json", exclude_none=True)
        for concept in concepts_used(relations, concepts)
        if concept.id in missing_ids
    ]
    edge_rows = [
        {
            "id": relation.id,
            "from_id": relation.from_id,
            "to_id": relation.to_id,
            "properties": relation.properties,
        }
        for relation in relations
    ]

    def write(transaction: Any) -> dict[str, int]:
        created = 0
        if concept_rows:
            created = transaction.run(
                """
                UNWIND $rows AS row
                MERGE (concept:Concept {id: row.id})
                ON CREATE SET concept += row,
                              concept.dataset = $dataset_id,
                              concept.candidate_batch = $batch_id
                RETURN count(concept) AS n
                """,
                rows=concept_rows,
                dataset_id=dataset_id,
                batch_id=batch_id,
            ).single()["n"]
        merged = transaction.run(
            """
            UNWIND $rows AS row
            MATCH (passage:Passage {id: row.from_id, dataset: $dataset_id})
            MATCH (concept:Concept {id: row.to_id})
            MERGE (passage)-[edge:DISCUSSES {id: row.id}]->(concept)
            SET edge += row.properties,
                edge.review_status = 'candidate',
                edge.dataset = $dataset_id,
                edge.candidate_batch = $batch_id
            RETURN count(edge) AS n
            """,
            rows=edge_rows,
            dataset_id=dataset_id,
            batch_id=batch_id,
        ).single()["n"]
        if merged != len(edge_rows):
            raise RuntimeError(
                f"Expected {len(edge_rows)} edges but merged {merged}; rolled back."
            )
        return {"concepts_created": created, "edges_merged": merged}

    with driver.session(database=database) as session:
        return session.execute_write(write)


def remove_batch(driver: Any, database: str, dataset_id: str, batch_id: str) -> dict[str, int]:
    """Delete only the edges and orphaned concepts created by one batch."""

    def delete(transaction: Any) -> dict[str, int]:
        edges = transaction.run(
            """
            MATCH ()-[edge:DISCUSSES]->()
            WHERE edge.candidate_batch = $batch_id AND edge.dataset = $dataset_id
            WITH collect(edge) AS edges
            FOREACH (edge IN edges | DELETE edge)
            RETURN size(edges) AS n
            """,
            batch_id=batch_id,
            dataset_id=dataset_id,
        ).single()["n"]
        concepts = transaction.run(
            """
            MATCH (concept:Concept)
            WHERE concept.candidate_batch = $batch_id
              AND concept.dataset = $dataset_id
              AND NOT (concept)--()
            WITH collect(concept) AS nodes
            FOREACH (node IN nodes | DELETE node)
            RETURN size(nodes) AS n
            """,
            batch_id=batch_id,
            dataset_id=dataset_id,
        ).single()["n"]
        return {"edges_deleted": edges, "concepts_deleted": concepts}

    with driver.session(database=database) as session:
        return session.execute_write(delete)


def open_driver() -> tuple[Any, Any, str]:
    """Connect only to the dedicated local corpus database."""
    from local_corpus_db import load_settings
    from neo4j import GraphDatabase

    from philosophy_influence_explorer.ingestion.curated_seed import DATASET_ID

    settings = load_settings()
    driver = GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_username, settings.neo4j_password.get_secret_value()),
    )
    driver.verify_connectivity()
    return driver, settings, DATASET_ID


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--relations", type=Path, default=DEFAULT_RELATIONS)
    parser.add_argument("--concepts", type=Path, default=DEFAULT_CONCEPTS)
    parser.add_argument("--batch-id", default=DEFAULT_BATCH_ID)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="Offline validation, no database access")
    sub.add_parser("check", help="Read-only comparison with the local database")
    apply = sub.add_parser("apply", help="Write candidate edges to the local database")
    apply.add_argument("--yes", action="store_true", help="Confirm the write")
    remove = sub.add_parser("remove", help="Delete the edges of one batch")
    remove.add_argument("--yes", action="store_true", help="Confirm the deletion")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    relations = load_records(args.relations, RelationRecord)
    concepts = load_records(args.concepts, ConceptRecord)
    result: dict[str, Any] = {"command": args.command, "batch_id": args.batch_id}
    result["batch"] = validate_batch(relations, concepts)

    if args.command == "validate":
        result["database_access"] = False
    elif args.command in {"apply", "remove"} and not args.yes:
        result["status"] = "not executed: add --yes to confirm"
    else:
        driver, settings, dataset_id = open_driver()
        try:
            database = settings.neo4j_database
            result["neo4j_uri"] = settings.neo4j_uri
            if args.command == "check":
                result["database"] = check_database(
                    driver, database, dataset_id, relations, concepts
                )
            elif args.command == "apply":
                result["written"] = apply_batch(
                    driver, database, dataset_id, args.batch_id, relations, concepts
                )
            else:
                result["deleted"] = remove_batch(driver, database, dataset_id, args.batch_id)
        finally:
            driver.close()

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

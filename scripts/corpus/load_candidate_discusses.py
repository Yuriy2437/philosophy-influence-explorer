"""Load candidate DISCUSSES edges for Cusanus and Frank into the local corpus database.

Commands:
  validate  Offline only. Validates the CSV files; no database access.
  check     Read-only. Reports which passages and concepts exist in the local database.
  apply     Writes the candidate edges (and any missing candidate concepts). Needs --yes.
  show      Read-only. Prints one passage with its candidate edge for manual review.
  promote   Applies the decisions of a filled review sheet to the edges. Needs --yes.
  remove    Deletes the edges (and orphaned concepts) of one batch. Needs --yes.

Database access is limited to the dedicated local corpus database (see
local_corpus_db.validate_local_endpoints). Every edge is written with
review_status=candidate. Graph expansion traverses only reviewed/curated edges,
so these edges do not change retrieval until a reviewer promotes them.
"""

from __future__ import annotations

import argparse
import csv
import datetime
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
DEFAULT_DECISIONS = (
    REPO_ROOT / "data" / "corpus" / "review-sheet-cusanus-frank-A-2026-12-29.csv"
)
DEFAULT_BATCH_ID = "cusanus-frank-2026-12-24"
DECISIONS = frozenset({"accept", "reject", "needs_text", ""})
PROMOTION_STATUSES = ("curated", "reviewed")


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


def read_decisions(path: Path) -> list[dict[str, str]]:
    """Read a review sheet saved by a spreadsheet program (comma or semicolon)."""
    if not path.exists():
        raise ValueError(f"File does not exist: {path}")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        header = stream.readline()
        delimiter = ";" if header.count(";") > header.count(",") else ","
        stream.seek(0)
        return [
            {key: (value or "").strip() for key, value in row.items() if key}
            for row in csv.DictReader(stream, delimiter=delimiter)
        ]


def validate_decisions(
    decisions: list[dict[str, str]],
    relations: list[RelationRecord],
) -> dict[str, int]:
    """Check review decisions; accepted rows must be confirmed against the text."""
    known_ids = {relation.id for relation in relations}
    problems: list[str] = []
    seen: set[str] = set()
    counts = {"accept": 0, "reject": 0, "needs_text": 0, "undecided": 0}

    for row in decisions:
        relation_id = row.get("relation_id", "")
        decision = row.get("decision", "").lower()
        if relation_id not in known_ids:
            problems.append(f"unknown relation_id: {relation_id!r}")
            continue
        if relation_id in seen:
            problems.append(f"duplicate relation_id: {relation_id}")
        seen.add(relation_id)
        if decision not in DECISIONS:
            problems.append(f"{relation_id}: decision must be accept, reject or needs_text")
            continue
        if decision == "accept" and row.get("text_checked", "").lower() != "yes":
            problems.append(f"{relation_id}: accept requires text_checked=yes")
        if decision == "reject" and not row.get("comment"):
            problems.append(f"{relation_id}: reject requires a comment")
        counts[decision or "undecided"] += 1

    if problems:
        shown = "\n".join(problems[:20])
        extra = f"\n... and {len(problems) - 20} more" if len(problems) > 20 else ""
        raise ValueError(f"Invalid review sheet:\n{shown}{extra}")
    return counts


def promotion_rows(decisions: list[dict[str, str]], status: str) -> list[dict[str, str]]:
    """Rows that change an edge: accepted ones get `status`, rejected ones `rejected`."""
    rows = []
    for row in decisions:
        decision = row.get("decision", "").lower()
        if decision in {"accept", "reject"}:
            rows.append(
                {
                    "id": row["relation_id"],
                    "status": status if decision == "accept" else "rejected",
                    "comment": row.get("comment", ""),
                }
            )
    return rows


def promote_batch(
    driver: Any,
    database: str,
    dataset_id: str,
    batch_id: str,
    rows: list[dict[str, str]],
    reviewer: str,
) -> dict[str, int]:
    """Set the review status of decided edges in one transaction."""

    def write(transaction: Any) -> dict[str, int]:
        changed = transaction.run(
            """
            UNWIND $rows AS row
            MATCH ()-[edge:DISCUSSES {id: row.id}]->()
            WHERE edge.candidate_batch = $batch_id
              AND edge.dataset = $dataset_id
              AND edge.review_status IN ['candidate', 'curated', 'reviewed', 'rejected']
            SET edge.review_status = row.status,
                edge.reviewed_by = $reviewer,
                edge.reviewed_at = $reviewed_at,
                edge.review_comment = row.comment
            RETURN count(edge) AS n
            """,
            rows=rows,
            batch_id=batch_id,
            dataset_id=dataset_id,
            reviewer=reviewer,
            reviewed_at=datetime.date.today().isoformat(),
        ).single()["n"]
        if changed != len(rows):
            raise RuntimeError(
                f"Expected {len(rows)} edges but changed {changed}; rolled back."
            )
        return {"edges_updated": changed}

    with driver.session(database=database) as session:
        return session.execute_write(write)


def show_relation(
    driver: Any, database: str, dataset_id: str, relation_id: str, chars: int
) -> dict[str, Any]:
    """Read-only view of one passage and its candidate edge (local console only)."""
    with driver.session(database=database) as session:
        record = session.run(
            """
            MATCH (passage:Passage)-[edge:DISCUSSES {id: $id}]->(concept:Concept)
            WHERE edge.dataset = $dataset_id
            RETURN passage.citation_label AS citation,
                   passage.text AS text,
                   concept.id AS concept,
                   edge.review_status AS status,
                   edge.confidence AS confidence,
                   edge.note_ru AS note
            """,
            id=relation_id,
            dataset_id=dataset_id,
        ).single()
    if record is None:
        raise RuntimeError(f"No DISCUSSES edge with id {relation_id}.")
    result = dict(record)
    result["text"] = (result["text"] or "")[:chars]
    return result


def remove_batch(
    driver: Any,
    database: str,
    dataset_id: str,
    batch_id: str,
    include_reviewed: bool = False,
) -> dict[str, int]:
    """Delete the batch's edges and orphaned concepts; reviewed edges are kept by default."""
    status_filter = "" if include_reviewed else "AND edge.review_status = 'candidate'"

    def delete(transaction: Any) -> dict[str, int]:
        edges = transaction.run(
            """
            MATCH ()-[edge:DISCUSSES]->()
            WHERE edge.candidate_batch = $batch_id AND edge.dataset = $dataset_id
            """ + status_filter + """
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
    show = sub.add_parser("show", help="Print one passage and its candidate edge")
    show.add_argument("relation_id")
    show.add_argument("--chars", type=int, default=2600)
    promote = sub.add_parser("promote", help="Apply a filled review sheet to the edges")
    promote.add_argument("--decisions", type=Path, default=DEFAULT_DECISIONS)
    promote.add_argument("--reviewer", required=True, help="Name recorded on each edge")
    promote.add_argument("--status", choices=PROMOTION_STATUSES, default="curated")
    promote.add_argument("--yes", action="store_true", help="Confirm the write")
    remove = sub.add_parser("remove", help="Delete the edges of one batch")
    remove.add_argument("--include-reviewed", action="store_true")
    remove.add_argument("--yes", action="store_true", help="Confirm the deletion")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    relations = load_records(args.relations, RelationRecord)
    concepts = load_records(args.concepts, ConceptRecord)
    result: dict[str, Any] = {"command": args.command, "batch_id": args.batch_id}
    result["batch"] = validate_batch(relations, concepts)

    decisions: list[dict[str, str]] = []
    if args.command == "promote":
        if not args.reviewer.strip():
            raise ValueError("--reviewer must not be blank.")
        decisions = read_decisions(args.decisions)
        result["decisions"] = validate_decisions(decisions, relations)

    if args.command == "validate":
        result["database_access"] = False
    elif args.command in {"apply", "remove", "promote"} and not args.yes:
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
            elif args.command == "show":
                result["relation"] = show_relation(
                    driver, database, dataset_id, args.relation_id, args.chars
                )
            elif args.command == "promote":
                result["updated"] = promote_batch(
                    driver,
                    database,
                    dataset_id,
                    args.batch_id,
                    promotion_rows(decisions, args.status),
                    args.reviewer.strip(),
                )
            else:
                result["deleted"] = remove_batch(
                    driver, database, dataset_id, args.batch_id, args.include_reviewed
                )
        finally:
            driver.close()

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

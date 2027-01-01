"""Offline tests for the candidate DISCUSSES loader (no database access)."""

import importlib.util
import json
from pathlib import Path

import pytest

from philosophy_influence_explorer.ingestion.models import (
    ConceptRecord,
    RelationRecord,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "corpus" / "load_candidate_discusses.py"


@pytest.fixture(scope="module")
def loader():
    spec = importlib.util.spec_from_file_location("load_candidate_discusses", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_concept(concept_id: str) -> ConceptRecord:
    return ConceptRecord(
        id=concept_id,
        canonical_label="x",
        label_en="x",
        label_ru="x",
        label_de="x",
        description="x",
        concept_family="x",
        review_status="candidate",
    )


def make_relation(**overrides) -> RelationRecord:
    values = {
        "id": "relation:a:discusses:b",
        "relation_type": "DISCUSSES",
        "from_id": "passage:a",
        "to_id": "concept:b",
        "properties_json": json.dumps(
            {"extraction_method": "assistant_proposed", "confidence": 0.7}
        ),
        "review_status": "candidate",
    }
    values.update(overrides)
    return RelationRecord(**values)


def test_repository_batch_is_valid_and_complete(loader) -> None:
    relations = loader.load_records(loader.DEFAULT_RELATIONS, RelationRecord)
    concepts = loader.load_records(loader.DEFAULT_CONCEPTS, ConceptRecord)

    summary = loader.validate_batch(relations, concepts)

    assert summary == {"relations": 117, "passages": 59, "concepts_used": 21}
    assert all(r.review_status.value == "candidate" for r in relations)


def test_valid_relation_passes(loader) -> None:
    summary = loader.validate_batch([make_relation()], [make_concept("concept:b")])

    assert summary["relations"] == 1


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"review_status": "reviewed"}, "review_status must be candidate"),
        ({"to_id": "concept:unknown"}, "unknown concept"),
        ({"from_id": "work:a"}, "from_id must be a passage"),
        (
            {"properties_json": json.dumps({"extraction_method": "x", "confidence": 2})},
            "confidence",
        ),
        ({"properties_json": json.dumps({"confidence": 0.5})}, "extraction_method"),
        (
            {
                "properties_json": json.dumps(
                    {
                        "extraction_method": "x",
                        "confidence": 0.5,
                        "review_status": "reviewed",
                    }
                )
            },
            "properties.review_status",
        ),
    ],
)
def test_invalid_relation_is_rejected(loader, overrides, message) -> None:
    with pytest.raises(ValueError, match=message):
        loader.validate_batch(
            [make_relation(**overrides)],
            [make_concept("concept:b")],
        )


def test_duplicate_relation_is_rejected(loader) -> None:
    with pytest.raises(ValueError, match="duplicate"):
        loader.validate_batch(
            [make_relation(), make_relation()],
            [make_concept("concept:b")],
        )


def test_validate_command_does_not_open_database(loader, monkeypatch, capsys) -> None:
    def fail():
        raise AssertionError("database must not be opened")

    monkeypatch.setattr(loader, "open_driver", fail)

    loader.main(["validate"])

    assert json.loads(capsys.readouterr().out)["database_access"] is False


@pytest.mark.parametrize("command", ["apply", "remove"])
def test_write_commands_need_confirmation(loader, monkeypatch, capsys, command) -> None:
    def fail():
        raise AssertionError("database must not be opened")

    monkeypatch.setattr(loader, "open_driver", fail)

    loader.main([command])

    assert "--yes" in json.loads(capsys.readouterr().out)["status"]


def sheet_row(relation_id="relation:a:discusses:b", **overrides) -> dict[str, str]:
    row = {
        "relation_id": relation_id,
        "decision": "",
        "text_checked": "",
        "comment": "",
    }
    row.update(overrides)
    return row


def test_repository_review_sheet_matches_batch(loader) -> None:
    relations = loader.load_records(loader.DEFAULT_RELATIONS, RelationRecord)
    decisions = loader.read_decisions(loader.DEFAULT_DECISIONS)
    batch_ids = {relation.id for relation in relations}

    assert len(decisions) == 60
    assert {row["relation_id"] for row in decisions} <= batch_ids
    assert len({row["relation_id"] for row in decisions}) == len(decisions)


def test_accept_requires_checked_text(loader) -> None:
    relations = [make_relation()]

    with pytest.raises(ValueError, match="text_checked"):
        loader.validate_decisions([sheet_row(decision="accept")], relations)

    counts = loader.validate_decisions(
        [sheet_row(decision="accept", text_checked="yes")], relations
    )
    assert counts["accept"] == 1


def test_reject_requires_comment(loader) -> None:
    with pytest.raises(ValueError, match="comment"):
        loader.validate_decisions([sheet_row(decision="reject")], [make_relation()])


@pytest.mark.parametrize(
    "row",
    [sheet_row("relation:unknown"), sheet_row(decision="maybe")],
)
def test_bad_decision_rows_are_rejected(loader, row) -> None:
    with pytest.raises(ValueError):
        loader.validate_decisions([row], [make_relation()])


def test_promotion_rows_use_requested_status(loader) -> None:
    decisions = [
        sheet_row("relation:1", decision="accept", text_checked="yes"),
        sheet_row("relation:2", decision="reject", comment="no"),
        sheet_row("relation:3", decision="needs_text"),
        sheet_row("relation:4"),
    ]

    rows = loader.promotion_rows(decisions, "curated")

    assert [(row["id"], row["status"]) for row in rows] == [
        ("relation:1", "curated"),
        ("relation:2", "rejected"),
    ]


@pytest.mark.parametrize("delimiter", [",", ";"])
def test_read_decisions_handles_bom_and_delimiter(loader, tmp_path, delimiter) -> None:
    path = tmp_path / "sheet.csv"
    header = delimiter.join(["relation_id", "decision", "text_checked", "comment"])
    line = delimiter.join(["relation:a", "accept", "yes", "ok"])
    path.write_text(f"{header}\n{line}\n", encoding="utf-8-sig")

    rows = loader.read_decisions(path)

    assert rows == [
        {"relation_id": "relation:a", "decision": "accept", "text_checked": "yes", "comment": "ok"}
    ]


def test_promote_without_yes_does_not_open_database(
    loader, monkeypatch, capsys, tmp_path
) -> None:
    relations = loader.load_records(loader.DEFAULT_RELATIONS, RelationRecord)
    path = tmp_path / "sheet.csv"
    path.write_text(
        f"relation_id,decision,text_checked,comment\n{relations[0].id},accept,yes,ok\n",
        encoding="utf-8",
    )

    def fail():
        raise AssertionError("database must not be opened")

    monkeypatch.setattr(loader, "open_driver", fail)

    loader.main(["promote", "--decisions", str(path), "--reviewer", "Tester"])

    output = json.loads(capsys.readouterr().out)
    assert output["decisions"]["accept"] == 1
    assert "--yes" in output["status"]

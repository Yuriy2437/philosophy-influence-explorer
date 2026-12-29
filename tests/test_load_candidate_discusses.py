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

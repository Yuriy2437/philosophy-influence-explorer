"""Offline tests for the application-format corpus exporter."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CURATED = ROOT / "data" / "curated"
SPEC = importlib.util.spec_from_file_location(
    "export_app_csv", ROOT / "scripts" / "corpus" / "export_app_csv.py"
)
exporter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(exporter)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_work(root: Path, local_id: str, texts: list[str]) -> str:
    folder = root / "normalized" / "cusanus" / local_id.split(":")[1]
    folder.mkdir(parents=True)
    lines = []
    for index, text in enumerate(texts, start=10):
        lines.append(
            json.dumps(
                {
                    "source_id": "cusanus-ru-1979-v1",
                    "local_work_id": local_id,
                    "pdf_leaf": index,
                    "start_char": 0,
                    "end_char": len(text),
                    "text": text,
                    "text_sha256": _digest(text),
                    "verification_status": "not_checked",
                },
                ensure_ascii=False,
            )
        )
    (folder / "pages.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"normalized/cusanus/{local_id.split(':')[1]}/pages.jsonl"


def _make_corpus(tmp_path: Path) -> Path:
    root = tmp_path / "corpus"
    root.mkdir()
    existing = _write_work(root, "cusanus:de-docta-ignorantia", ["Первая страница.", "Вторая."])
    new = _write_work(root, "cusanus:de-coniecturis", ["О предположениях.", "   ", "Третья."])
    common = {
        "source_id": "cusanus-ru-1979-v1",
        "language": "ru",
        "author": "cusanus",
        "translators": [],
    }
    catalog = {
        "sources": [{"id": "cusanus-ru-1979-v1"}],
        "works": [
            {
                **common,
                "local_work_id": "cusanus:de-docta-ignorantia",
                "title": "Об учёном незнании",
                "existing_project_work_id": "work:cusanus:de-docta-ignorantia",
                "pages_path": existing,
            },
            {
                **common,
                "local_work_id": "cusanus:de-coniecturis",
                "title": "О предположениях",
                "existing_project_work_id": None,
                "pages_path": new,
            },
        ],
    }
    (root / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
    return root


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_export_adds_candidate_passages_and_keeps_existing_records(tmp_path: Path) -> None:
    root = _make_corpus(tmp_path)
    out = tmp_path / "app-import"
    before = _rows(CURATED / "passages.csv")

    summary = exporter.export(root, CURATED, out)

    after = _rows(out / "passages.csv")
    assert summary["new_passages"] == 4
    assert summary["new_works"] == 1
    assert summary["skipped_blank_fragments"] == 1
    assert summary["seeded"] is False
    assert len(after) == len(before) + 4
    assert [row["id"] for row in after[: len(before)]] == [row["id"] for row in before]

    added = after[len(before) :]
    assert {row["review_status"] for row in added} == {"candidate"}
    assert {row["verification_status"] for row in added} == {"not_checked"}
    assert {row["acquisition_method"] for row in added} == {"ocr"}
    assert {row["license_status"] for row in added} == {"rights_to_verify"}
    assert {row["verification_reference"] for row in added} == {""}


def test_export_does_not_modify_existing_work_or_source_rows(tmp_path: Path) -> None:
    root = _make_corpus(tmp_path)
    out = tmp_path / "app-import"
    exporter.export(root, CURATED, out)

    old_works = {row["id"]: row for row in _rows(CURATED / "works.csv")}
    new_works = {row["id"]: row for row in _rows(out / "works.csv")}
    assert all(new_works[key] == value for key, value in old_works.items())
    assert "work:cusanus:de-coniecturis" in new_works


def test_export_refuses_output_inside_repository(tmp_path: Path) -> None:
    root = _make_corpus(tmp_path)
    with pytest.raises(ValueError, match="outside the Git repository"):
        exporter.export(root, CURATED, ROOT / "data" / "corpus" / "forbidden-output")


def test_export_rejects_tampered_fragment(tmp_path: Path) -> None:
    root = _make_corpus(tmp_path)
    path = root / "normalized" / "cusanus" / "de-coniecturis" / "pages.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace("Третья", "Чужая"), encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        exporter.export(root, CURATED, tmp_path / "app-import")


def test_export_rejects_work_without_metadata(tmp_path: Path) -> None:
    root = _make_corpus(tmp_path)
    catalog_path = root / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    catalog["works"][1]["local_work_id"] = "cusanus:unknown-work"
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="No metadata for work"):
        exporter.export(root, CURATED, tmp_path / "app-import")

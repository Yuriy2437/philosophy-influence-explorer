"""Export the offline staging corpus to application-format CSV files.

No database, network, embedding, or generation access. The output directory is
local only and must stay outside the Git repository.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

PROVENANCE_COLUMNS = [
    "acquisition_method",
    "prepared_by",
    "verification_status",
    "verification_reference",
]

ACCESS_NOTE = (
    "Local-only full text from a user-supplied PDF text layer extracted with "
    "pdftotext. Not visually checked. Public distribution and external "
    "provider processing are not established."
)

SOURCES = {
    "cusanus-ru-1979-v1": {
        "author": "cusanus",
        "suffix": "ru-1979-v1",
        "title": "Николай Кузанский. Сочинения в двух томах. Т. 1 (Философское наследие, т. 80)",
        "authors": "Николай Кузанский",
        "year": 1979,
        "short": "Кузанский, Сочинения, т. 1 (1979)",
    },
    "cusanus-ru-1980-v2": {
        "author": "cusanus",
        "suffix": "ru-1980-v2",
        "title": "Николай Кузанский. Сочинения в двух томах. Т. 2 (Философское наследие, т. 82)",
        "authors": "Николай Кузанский",
        "year": 1980,
        "short": "Кузанский, Сочинения, т. 2 (1980)",
    },
    "frank-ru-1990": {
        "author": "frank",
        "suffix": "ru-1990",
        "title": "С. Л. Франк. Сочинения",
        "authors": "С. Л. Франк",
        "year": 1990,
        "short": "Франк, Сочинения (1990)",
    },
}

# Original-work titles and approximate composition years. Frank titles have no
# verified English/German forms yet, so the Russian title is used as a placeholder.
WORKS = {
    "cusanus:de-coniecturis": ("De coniecturis", 1442),
    "cusanus:de-deo-abscondito": ("De Deo abscondito", 1444),
    "cusanus:de-quaerendo-deum": ("De quaerendo Deum", 1445),
    "cusanus:de-filiatione-dei": ("De filiatione Dei", 1445),
    "cusanus:de-dato-patris-luminum": ("De dato patris luminum", 1446),
    "cusanus:de-genesi": ("De genesi", 1447),
    "cusanus:idiota-de-sapientia": ("Idiota de sapientia", 1450),
    "cusanus:idiota-de-mente": ("Idiota de mente", 1450),
    "cusanus:idiota-de-staticis-experimentis": ("Idiota de staticis experimentis", 1450),
    "cusanus:apologia-doctae-ignorantiae": ("Apologia doctae ignorantiae", 1449),
    "cusanus:de-visione-dei": ("De visione Dei", 1453),
    "cusanus:de-beryllo": ("De beryllo", 1458),
    "cusanus:de-possest": ("De possest", 1460),
    "cusanus:de-non-aliud": ("De non aliud", 1462),
    "cusanus:de-ludo-globi": ("De ludo globi", 1463),
    "cusanus:compendium": ("Compendium", 1463),
    "cusanus:de-venatione-sapientiae": ("De venatione sapientiae", 1463),
    "cusanus:de-apice-theoriae": ("De apice theoriae", 1464),
    "frank:nietzsche-ethics": (None, 1902),
    "frank:politics-and-ideas": (None, 1906),
    "frank:ethics-of-nihilism": (None, 1909),
    "frank:krushenie-kumirov": (None, 1924),
}


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames or []), list(reader)


def write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row.get(name, "") for name in fields})


def read_jsonl(path: Path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def source_id(catalog_id: str) -> str:
    meta = SOURCES[catalog_id]
    return f"source:{meta['author']}:{meta['suffix']}"


def ensure_outside_repo(out: Path) -> None:
    resolved = out.resolve()
    if resolved == REPO_ROOT or REPO_ROOT in resolved.parents:
        raise ValueError("The output directory must be outside the Git repository.")


def build_source_rows(catalog: dict) -> list[dict[str, str]]:
    rows = []
    for item in catalog["sources"]:
        meta = SOURCES.get(item["id"])
        if meta is None:
            raise ValueError(f"Unknown catalog source: {item['id']}")
        rows.append(
            {
                "id": source_id(item["id"]),
                "citation_key": item["id"],
                "title": meta["title"],
                "authors": meta["authors"],
                "publication_year": str(meta["year"]),
                "source_type": "scanned_edition_text_layer",
                "url": "",
                "license_status": "rights_to_verify",
                "access_note": ACCESS_NOTE,
                "review_status": "candidate",
            }
        )
    return rows


def build_work_row(item: dict) -> dict[str, str]:
    local_id = item["local_work_id"]
    if local_id not in WORKS:
        raise ValueError(f"No metadata for work: {local_id}")
    latin_title, year = WORKS[local_id]
    is_cusanus = item["author"] == "cusanus"
    title_ru = item["title"]
    title_en = title_de = latin_title or title_ru
    return {
        "id": f"work:{local_id}",
        "philosopher_id": f"philosopher:{item['author']}",
        "title": latin_title or title_ru,
        "title_en": title_en,
        "title_ru": title_ru,
        "title_de": title_de,
        "original_language": "la" if is_cusanus else "ru",
        "publication_year": str(year),
        "work_kind": "primary_text",
        "is_translation": "true" if is_cusanus else "false",
        "source_id": source_id(item["source_id"]),
        "license_status": "rights_to_verify",
        "review_status": "candidate",
    }


def load_fragments(root: Path, item: dict) -> tuple[list[dict], int]:
    fragments, skipped = [], 0
    for record in read_jsonl(root / item["pages_path"]):
        text = record["text"]
        if sha256_text(text) != record["text_sha256"]:
            raise ValueError(
                f"{item['local_work_id']}: hash mismatch at leaf {record['pdf_leaf']}."
            )
        if record["source_id"] != item["source_id"]:
            raise ValueError(f"{item['local_work_id']}: source mismatch.")
        if not text.strip():
            skipped += 1
            continue
        fragments.append(record)
    return fragments, skipped


def build_passage_rows(item: dict, fragments: list[dict]) -> list[dict[str, str]]:
    meta = SOURCES[item["source_id"]]
    work_id = f"work:{item['local_work_id']}"
    rows = []
    for order, record in enumerate(fragments, start=1):
        leaf = record["pdf_leaf"]
        rows.append(
            {
                "id": f"passage:{item['local_work_id']}:{meta['suffix']}:leaf{leaf:03d}",
                "work_id": work_id,
                "source_id": source_id(item["source_id"]),
                "language": item["language"],
                "text": record["text"],
                "text_kind": "primary_quote",
                "is_verbatim": "true",
                "is_machine_generated": "false",
                "is_editorial": "false",
                "translation_of_passage_id": "",
                "position_label": (
                    f"PDF-лист {leaf}, знаки {record['start_char']}–{record['end_char']}"
                ),
                "section_order": str(order),
                "citation_label": f"{meta['short']}, PDF-лист {leaf}",
                "license_status": "rights_to_verify",
                "review_status": "candidate",
                "acquisition_method": "ocr",
                "prepared_by": "not_recorded",
                "verification_status": "not_checked",
                "verification_reference": "",
            }
        )
    return rows


def relation_row(rel_id: str, kind: str, from_id: str, to_id: str, props: dict) -> dict[str, str]:
    return {
        "id": rel_id,
        "relation_type": kind,
        "from_id": from_id,
        "to_id": to_id,
        "properties_json": json.dumps(props, ensure_ascii=False),
        "review_status": "candidate",
    }


def export(root: Path, curated: Path, out: Path, *, validate: bool = True) -> dict:
    ensure_outside_repo(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError("The output directory already exists and is not empty.")
    catalog_path = root / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))

    out.mkdir(parents=True, exist_ok=True)
    for name in ("philosophers.csv", "concepts.csv"):
        (out / name).write_bytes((curated / name).read_bytes())

    src_fields, src_rows = read_csv(curated / "sources.csv")
    work_fields, work_rows = read_csv(curated / "works.csv")
    pas_fields, pas_rows = read_csv(curated / "passages.csv")
    rel_fields, rel_rows = read_csv(curated / "relations.csv")
    pas_fields = pas_fields + [c for c in PROVENANCE_COLUMNS if c not in pas_fields]

    new_sources = build_source_rows(catalog)
    existing_ids = {row["id"] for row in src_rows}
    if any(row["id"] in existing_ids for row in new_sources):
        raise ValueError("A new source ID collides with an existing source.")
    src_rows += new_sources

    existing_works = {row["id"] for row in work_rows}
    seen_passages = {row["id"] for row in pas_rows}
    new_works = new_passages = new_relations = skipped_total = 0

    for item in catalog["works"]:
        fragments, skipped = load_fragments(root, item)
        skipped_total += skipped
        existing_id = item.get("existing_project_work_id")
        if existing_id:
            if existing_id not in existing_works:
                raise ValueError(f"Unknown existing work: {existing_id}")
            item = {**item, "local_work_id": existing_id.removeprefix("work:")}
        else:
            row = build_work_row(item)
            work_rows.append(row)
            existing_works.add(row["id"])
            new_works += 1
            rel_rows.append(
                relation_row(
                    f"relation:{item['author']}:wrote:{item['local_work_id']}:local",
                    "WROTE",
                    f"philosopher:{item['author']}",
                    row["id"],
                    {"role": "author", "certainty": 1.0},
                )
            )
            new_relations += 1
        for passage in build_passage_rows(item, fragments):
            if passage["id"] in seen_passages:
                raise ValueError(f"Duplicate passage ID: {passage['id']}")
            seen_passages.add(passage["id"])
            pas_rows.append(passage)
            rel_rows.append(
                relation_row(
                    f"relation:{passage['id'].removeprefix('passage:')}:has-passage",
                    "HAS_PASSAGE",
                    passage["work_id"],
                    passage["id"],
                    {"order": int(passage["section_order"])},
                )
            )
            new_passages += 1
            new_relations += 1

    write_csv(out / "sources.csv", src_fields, src_rows)
    write_csv(out / "works.csv", work_fields, work_rows)
    write_csv(out / "passages.csv", pas_fields, pas_rows)
    write_csv(out / "relations.csv", rel_fields, rel_rows)

    summary = {
        "status": "exported",
        "new_sources": len(new_sources),
        "new_works": new_works,
        "new_passages": new_passages,
        "new_relations": new_relations,
        "skipped_blank_fragments": skipped_total,
        "total_passages": len(pas_rows),
        "database_access": False,
        "network_access": False,
        "seeded": False,
        "catalog_sha256": hashlib.sha256(catalog_path.read_bytes()).hexdigest(),
    }
    (out / "MANIFEST.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if validate:
        sys.path.insert(0, str(REPO_ROOT / "src"))
        from philosophy_influence_explorer.ingestion.validators import validate_curated_corpus

        loaded = validate_curated_corpus(out, for_seed=True)
        summary["validated_records"] = {name: len(items) for name, items in loaded.items()}
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Offline corpus directory")
    parser.add_argument("--curated", type=Path, default=REPO_ROOT / "data" / "curated")
    parser.add_argument("--out", type=Path, required=True, help="New directory outside Git")
    parser.add_argument("--no-validate", action="store_true")
    args = parser.parse_args()
    result = export(args.root, args.curated, args.out, validate=not args.no_validate)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

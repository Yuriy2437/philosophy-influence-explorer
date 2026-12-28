# Curated corpus data

This directory contains the small, version-controlled starter corpus for Philosophy Influence Explorer.

The corpus is deliberately small. It exists to validate the data model, source provenance, multilingual metadata, ingestion workflow, and future GraphRAG retrieval. It is not a complete scholarly edition or a replacement for critical editions.

## Directory layout

```text
curated/
  philosophers.csv  # Controlled philosopher records
  works.csv         # Works, editions, and corpus units
  concepts.csv      # Controlled concept vocabulary
  sources.csv       # Bibliographic and rights/provenance records
  passages.csv      # Citable passages, summaries, and notes
  relations.csv     # Curated graph relationships

schemas/
  passage.schema.json
  relation.schema.json
```

## Text kinds

| `text_kind`             | Meaning                                                  | `is_verbatim` |
| ----------------------- | -------------------------------------------------------- | ------------: |
| `primary_quote`         | Short quotation from an identified source                |        `true` |
| `editorial_summary`     | Original explanatory summary written for this project    |       `false` |
| `bibliographic_note`    | Project-authored bibliographic or contextual note        |       `false` |
| `translation_reference` | Metadata describing a translation without reproducing it |       `false` |

An `editorial_summary` is not a published translation, and must never be presented as one in the API or UI.

## Rights policy

- Only short quotations from identified source records may be stored as `primary_quote`.
- Modern translations are not copied into this repository unless their licence explicitly permits redistribution.
- Online availability does not by itself establish a redistribution right.
- Each passage must reference a `source_id` and a `license_status`.
- The Git-tracked starter corpus in `curated/` does not include verbatim text from Semyon Frank's _Непостижимое_. A separate local-only working corpus does (see below).

## Local full-text working corpus (not tracked in Git)

A dedicated local Neo4j instance (`docker-compose.corpus-local.yml`, container `philosophy-corpus-neo4j`) holds a full-text working corpus exported by `scripts/corpus/export_app_csv.py` from user-supplied OCR text layers. At the 2026-12-24 check it contained 1,387 passages: 830 for Cusanus (Russian translations of 1979 and 1980) and 550 for Frank (Russian edition of 1990).

- Its sources are recorded as `rights_to_verify`; public distribution, cloud hosting, and processing by external providers are not established.
- The text is not committed to this repository, is not loaded into cloud databases (including Neo4j Aura), and is not sent to external services.
- The OCR text is `not_checked` and carries errors.
- Statements in this README about the starter corpus apply to the files in `curated/`.

## Concept and relation candidates

Candidate concepts and candidate `DISCUSSES` relations for Cusanus and Frank, based on the local working corpus, are tracked in `corpus/discusses-candidates-cusanus-frank-2026-12-24.csv` and described in `../docs/concept-candidates-cusanus-frank.md`.

- All of them have `review_status: candidate`.
- Passage identifiers in the relation file refer to the local working corpus and do not exist in `curated/passages.csv`; therefore the file is not part of `curated/relations.csv` and is not validated against it.
- Concept rows added to `curated/concepts.csv` as `candidate` are proposals and are not evidence of historical influence.

## Editorial review

The corpus is prepared as a technical starter pack and requires scholarly review before release. Each record has `review_status`:

- `curated`: supplied and checked by the project curator;
- `reviewed`: reviewed by a domain expert;
- `candidate`: proposed data not yet approved;
- `rejected`: excluded from user-facing retrieval.

## Stable identifiers

Identifiers are stable and application-generated. Examples:

```text
philosopher:cusanus
work:cusanus:de-docta-ignorantia
concept:docta-ignorantia
source:hegel:gutenberg-6729
passage:cusanus:ddi:1.4:la
relation:passage:cusanus-ddi-1-4:discusses:coincidentia-oppositorum
```

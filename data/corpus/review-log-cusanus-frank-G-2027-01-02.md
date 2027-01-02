# Package G: Cusanus concept links

Batch ID: `cusanus-frank-G-2027-01-02`
Operation date: 2027-01-02
Reviewer: `Yuriy`
Evidence basis: OCR text; PDF scans were not checked.

## Versioned files

- `discusses-candidates-cusanus-frank-G-2027-01-02.csv`
- `review-sheet-cusanus-frank-G-2027-01-02.csv`

## Accepted links

| Work | Volume | PDF leaf | Concept |
|---|---:|---:|---|
| de-docta-ignorantia | 1 | 64 | symbol-mirror-enigma |
| de-beryllo | 2 | 95 | symbol-mirror-enigma |
| compendium | 2 | 321 | symbol-mirror-enigma |
| de-non-aliud | 2 | 180 | non-aliud |
| de-non-aliud | 2 | 181 | non-aliud |
| de-non-aliud | 2 | 227 | non-aliud |

## Confirmed execution results

Source: command outputs supplied by the user in the project conversation.
These are recorded results, not a new database verification.

1. Offline batch validation:
   - relations: 6
   - passages: 6
   - concepts_used: 2
   - database_access: false

2. Offline review-sheet validation:
   - review_rows: 6
   - complete_coverage: true
   - accept: 6
   - reject: 0
   - needs_text: 0
   - undecided: 0
   - database_access: false

3. Pre-apply database check:
   - endpoint: bolt://localhost:7688
   - passages_expected / passages_found: 6 / 6
   - passages_missing: []
   - concepts_expected / concepts_found: 2 / 2
   - concepts_to_create: []
   - edges_already_present: 0
   - Existing-edge check matched relation IDs, not all endpoint pairs.

4. apply --yes:
   - concepts_created: 0
   - edges_merged: 6

5. promote --reviewer Yuriy --status curated --yes:
   - accept: 6
   - edges_updated: 6

## Status and limitations

The six database edges were promoted to curated.
The relation CSV intentionally retains candidate status as the loader input.
The review sheet records the accepted decisions separately.

Confidence 0.9 was proposed by the assistant as an uncalibrated assessment
of passage-concept relevance. The user authorized loading all six candidates
with this value before apply. It is not a measured probability.

Acceptance is based on OCR, without verification against PDF scans.
These DISCUSSES links do not establish historical influence.
No post-promotion retrieval test has been performed in this workflow.
Package F was not modified by the recorded package G commands.

## Replay warning

This package has already been applied and promoted in the local database.
Do not rerun apply merely to synchronize Git: apply resets matching edges
to candidate. This record is an audit trail, not an instruction to replay
database writes.

# Frank Corpus Audit

Audit date: 2026-11-11.

Repository baseline: `ceb6545`.

Scope: inspection of the supplied curated records and implementation.
No external edition, rights verification, live retrieval run, or generation
request was performed as part of this audit.

## Corpus findings

The inspected corpus contains three Frank passage records:

| Passage suffix | Material type              | Source                     |
| -------------- | -------------------------- | -------------------------- |
| `meta:ru`      | Project bibliographic note | Frank bibliographic record |
| `summary:en`   | Project editorial summary  | Project editorial source   |
| `summary:de`   | Project editorial summary  | Project editorial source   |

All three records have `is_verbatim=false` and `is_editorial=true`.

No verbatim Frank passage is included in the inspected corpus.

The three language records must not be treated as three independent
scholarly witnesses. They express a shared project-level characterization.

The work's `primary_text` classification describes the work, not the
evidence type of every associated passage.

## Source and rights limitations

The Frank bibliographic source has no URL and explicitly states that
no verbatim text is included pending an audit of a specific source
and its licence.

Its rights status remains `rights_to_verify`.

The editorial source identifies its records as project-authored materials,
not published translations.

Review status does not resolve source or rights verification.

## Retrieval and evidence handling

Semantic retrieval supports `is_verbatim` and `is_editorial` filters.

With `is_verbatim=true` and `is_editorial=false`, the inspected Frank
records are excluded from semantic results.

Graph expansion also supports these filters for related passages.
It does not re-filter caller-supplied seeds. This audit does not separately
verify filter forwarding by the composing service.

Graph expansion traverses only `reviewed` or `curated` DISCUSSES edges.
This is edge acceptance, not approval of the retrieved passage's content.

Evidence preparation deduplicates by passage ID and rejects conflicting
records for an identical ID. It does not identify independent witnesses
or assess answer sufficiency.

## Information supplied to generation

The generation payload includes passage text and these provenance fields:

- source and work IDs;
- citation label;
- language and text kind;
- review status;
- verbatim, editorial, and machine-generated flags.

It does not include full source records, source URLs, source access notes,
licensing fields, translation references, or a separate position label.

The current system instruction distinguishes editorial summaries from
primary quotations and translations, prohibits unsupported additions,
and warns against inferring influence or independent corroboration from
shared concepts.

These instructions are not an independent semantic verification mechanism.
Structure and reference validation do not establish claim support.

## Derivation metadata ambiguity

The editorial summaries reference the Russian note through
`translation_of_passage_id`.

Ingestion deliberately creates a `TRANSLATION_OF` edge with
`status=editorial_summary_of` for editorial summaries.

This preserves a derivation link but overloads translation terminology.

No CSV references or graph relationships were changed in this audit.
A future model decision should distinguish translation from editorial
derivation and account for existing ingestion and stored relationships.

## Current research boundary

The records may be presented as project notes about Frank, with their
editorial character disclosed.

They do not provide primary-text support for:

- detailed reconstruction of arguments in The Unknowable;
- comparisons of specific formulations across Frank, Cusa, and Hegel;
- quotations or published translations of Frank;
- a documented historical influence chain.

## Next bounded task

Select one concrete research question and a specific source edition.

Before adding a passage:

1. Record the edition and a stable locator.
2. Check the relevant source and reuse constraints.
3. Verify the proposed transcription against that source.
4. Classify quotation, translation, and editorial explanation separately.
5. State what the passage supports and what remains unsupported.

Do not add influence edges merely because passages discuss related concepts.

## Changes made

None to corpus data, application code, prompts, database contents,
or historical evaluation results.

## Follow-up: primary-text candidate located

Follow-up date: 2026-11-11.

A candidate passage has been located in:

Frank, S. L. Sochineniya. Moscow: Pravda, 1990.
Work: Nepostizhimoe.
Section: Introduction.
Printed page: 196.
Original PDF leaf: 198 (one-based).

Digital source:
https://imwerden.de/publ-15109

PDF:
https://imwerden.de/pdf/frank_sochineniya_1990__ocr.pdf

The uploaded PDF and the separately supplied page confirm the locator.
Text extraction is available but contains OCR errors. Final visual
verification of the transcription remains pending.

### Candidate research question

In what sense does Frank distinguish the unknowable from what is
inaccessible to experiential consciousness?

### Proposed passage boundaries

Start:
"Если мы возьмем сначала «непостижимое» в буквальном смысле"

End:
"что остается недоступным нашей постигающей мысли."

The full passage is not reproduced in this audit.

### Draft assessment criteria

A supported answer should:

- distinguish accessibility to experiential consciousness from
  accessibility to comprehending cognition;
- preserve the author's qualification that the assumption is, at this
  stage, hypothetical in its real significance;
- avoid presenting this introductory distinction as the completed
  argument of the book;
- avoid inferring historical influence from this passage.

These are draft criteria, not author-approved evaluation requirements.

### Release decision

The candidate has not been added to curated CSV data, Neo4j,
public API evidence, or live provider evaluation.

Retain `rights_to_verify`.

The quotation exception, public dataset redistribution, public API use,
and external-provider processing must not be treated as interchangeable
permissions.

No claim of worldwide public-domain status or a reusable source licence
has been established.

## Follow-up: local full-text working corpus, 2026-12-24

Scope: read-only Cypher queries against the local Neo4j instance, and review of search output. No corpus data, application code, prompts, or evaluation results were changed.

### Correction to the earlier boundary

The findings above describe the Git-tracked starter corpus. The local working corpus is different: the same Neo4j instance holds full-text OCR passages from the 1990 volume. Passage counts by work (Cypher on `work_id STARTS WITH 'work:frank:'`):

| Work                            | Language | Passages |
| ------------------------------- | -------- | -------: |
| `work:frank:nepostizhimoe`      | ru       |      380 |
| `work:frank:nepostizhimoe`      | en       |        1 |
| `work:frank:nepostizhimoe`      | de       |        1 |
| `work:frank:krushenie-kumirov`  | ru       |       69 |
| `work:frank:nietzsche-ethics`   | ru       |       55 |
| `work:frank:ethics-of-nihilism` | ru       |       33 |
| `work:frank:politics-and-ideas` | ru       |       11 |

The 380 Russian passages of _Непостижимое_ are page-sized units (one PDF leaf each, about 2,400 characters) with `text_kind: primary_quote`, `acquisition_method: ocr`, `verification_status: not_checked`, `license_status: rights_to_verify`. The English and German records remain the project editorial summaries. A separate Neo4j Aura instance checked the same day holds only the three editorial records.

### Explicit references to Cusanus in the Frank text

These are textual citations by Frank. They do not establish a historical influence chain and must not be presented as one.

| Passage             | Content (paraphrase)                                                                                       |
| ------------------- | ---------------------------------------------------------------------------------------------------------- |
| `…:ru-1990:leaf292` | Chapter IV is titled _De docta ignorantia_                                                                 |
| `…:ru-1990:leaf294` | Frank names Cusanus' _non aliud_                                                                           |
| `…:ru-1990:leaf467` | Frank quotes the formula _attingitur inattingibile inattingibiliter_                                       |
| `…:ru-1990:leaf512` | Frank retells Cusanus' "wall of opposites" and "paradise of coincidence" and rejects the label "pantheism" |
| `…:ru-1990:leaf526` | Frank recalls Cusanus' statement on the unity of Creator and creation                                      |

### Candidate relations

Candidate `DISCUSSES` relations (117 rows, 59 passages, 21 concepts) were prepared in `data/corpus/discusses-candidates-cusanus-frank-2026-12-24.csv`. Confidence values are the reviewer's subjective ratings, not measurements. All rows have `review_status: candidate`, and graph expansion traverses only `reviewed` or `curated` edges, so they do not affect retrieval.

### Remaining limits

- Only the first part of some passages was read; the OCR text was not visually verified.
- Cusanus is read in the 1979 and 1980 Russian translations; Latin originals are not in the corpus.
- _Предмет знания_, _Душа человека_, _С нами Бог_ and _Реальность и человек_ are not in the corpus; concepts that depend on them (love, beauty, evil, freedom on the Frank side) have incomplete pairs.
- The frequency-ranked and semantic-search candidates are retrieval leads. Relevance of each passage to a concept requires reading and, where needed, expert review.

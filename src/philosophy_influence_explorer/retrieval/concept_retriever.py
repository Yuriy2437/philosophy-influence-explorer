"""Find the concepts a query names and return their curated passages.

This complements semantic search for queries whose wording differs from the
source text (for example "сверхсущее" versus "сверхбытийственный"): the query
is matched against concept labels and curated aliases, and passages that are
linked to the matched concepts by reviewed or curated DISCUSSES edges are
returned. Matching is lexical and deterministic; it is not a claim of
historical influence.
"""

from __future__ import annotations

import csv
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from neo4j.exceptions import Neo4jError

from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient
from philosophy_influence_explorer.retrieval.graph_context_retriever import (
    GraphContextEdge,
    GraphContextPassage,
)
from philosophy_influence_explorer.retrieval.passage_indexer import DATASET_ID
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageConcept,
    PassageSearchFilters,
)

_ALLOWED_EDGE_STATUSES = ("reviewed", "curated")
_STEM_LENGTH = 4
_PREFIXES = ("не", "без", "сверх", "над")
_STOPWORDS = frozenset(
    """
    the and of
    все всё его ее их для при над под про без так тот что как это или
    бог бога богу богом боге божий божья богов
    сторону стороны такое таким
    """.split()
)
_WORD = re.compile(r"[a-zа-я]+")


@dataclass(frozen=True)
class ConceptMatch:
    """A concept named by the query, with the evidence for the match."""

    concept: PassageConcept
    score: float
    matched_stems: tuple[str, ...]


@dataclass(frozen=True)
class ConceptPassagePath:
    """A concept and one passage linked to it by an accepted edge."""

    concept: PassageConcept
    edge: GraphContextEdge
    passage: GraphContextPassage


@dataclass(frozen=True)
class ConceptContextResult:
    """Matched concepts and the passages retrieved through them."""

    matches: tuple[ConceptMatch, ...]
    paths: tuple[ConceptPassagePath, ...]


def _stems(text: str) -> set[str]:
    normalized = text.lower().replace("ё", "е")
    stems: set[str] = set()
    for word in _WORD.findall(normalized):
        if len(word) < 3 or word in _STOPWORDS:
            continue
        stems.add(word[:_STEM_LENGTH])
        for prefix in _PREFIXES:
            rest = word[len(prefix):]
            if word.startswith(prefix) and len(rest) >= 3:
                stems.add(rest[:_STEM_LENGTH])
    return stems


def load_aliases(path: Path) -> dict[str, tuple[str, ...]]:
    """Read concept_id,alias rows into a mapping of concept id to aliases."""
    aliases: dict[str, list[str]] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            concept_id = (row.get("concept_id") or "").strip()
            alias = (row.get("alias") or "").strip()
            if concept_id and alias:
                aliases.setdefault(concept_id, []).append(alias)
    return {key: tuple(values) for key, values in aliases.items()}


def match_concepts(
    query: str,
    concepts: Sequence[PassageConcept],
    aliases: Mapping[str, Sequence[str]] | None = None,
    *,
    limit: int = 2,
    min_score: float = 0.3,
    relative_score: float = 0.5,
) -> list[ConceptMatch]:
    """Return the concepts whose labels or aliases the query names.

    Stems shared by few concepts weigh more than common ones. A concept is
    kept when its score reaches min_score and at least relative_score of the
    best score, so a weak secondary match does not add noise.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1.")

    query_stems = _stems(query)
    if not query_stems:
        return []

    concept_stems: dict[str, set[str]] = {}
    for concept in concepts:
        texts = [
            concept.canonical_label,
            concept.label_en,
            concept.label_ru,
            concept.label_de,
            *(aliases or {}).get(concept.id, ()),
        ]
        stems = _stems(" ".join(text for text in texts if text))
        if stems:
            concept_stems[concept.id] = stems

    frequency = Counter(
        stem for stems in concept_stems.values() for stem in stems
    )
    by_id = {concept.id: concept for concept in concepts}

    scored: list[ConceptMatch] = []
    for concept_id, stems in concept_stems.items():
        matched = query_stems & stems
        if not matched:
            continue
        score = sum(1 / frequency[stem] for stem in matched) / math.sqrt(
            len(stems)
        )
        scored.append(
            ConceptMatch(
                concept=by_id[concept_id],
                score=round(score, 4),
                matched_stems=tuple(sorted(matched)),
            )
        )

    scored.sort(key=lambda match: (-match.score, match.concept.id))
    if not scored:
        return []
    best = scored[0].score
    kept = [
        match
        for match in scored
        if match.score >= min_score and match.score >= relative_score * best
    ]
    return kept[:limit]


class ConceptRetriever:
    """Retrieve passages through concepts named in the query."""

    def __init__(
        self,
        *,
        client: Neo4jClient,
        aliases: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self._client = client
        self._aliases = aliases

    def list_concepts(self) -> list[PassageConcept]:
        """Read every concept of the dataset with its labels."""
        query = """
        MATCH (concept:Concept)
        WHERE concept.dataset = $dataset_id
        RETURN concept {
            .id,
            .canonical_label,
            .concept_family,
            .label_en,
            .label_ru,
            .label_de
        } AS concept
        ORDER BY concept.id ASC
        """
        records = self._run(query, dataset_id=DATASET_ID)
        return [PassageConcept(**record["concept"]) for record in records]

    def passages_for_concepts(
        self,
        concept_ids: Sequence[str],
        *,
        per_concept_limit: int = 5,
        filters: PassageSearchFilters | None = None,
        exclude_ids: Sequence[str] = (),
    ) -> list[ConceptPassagePath]:
        """Return up to per_concept_limit accepted passages per concept."""
        if per_concept_limit < 1:
            raise ValueError("per_concept_limit must be at least 1.")

        ordered_ids = list(dict.fromkeys(concept_ids))
        if not ordered_ids:
            return []

        normalized_filters = (
            filters.normalized()
            if filters is not None
            else PassageSearchFilters()
        )

        query = """
        MATCH (related:Passage)-[edge:DISCUSSES]->(concept:Concept)
        WHERE concept.id IN $concept_ids
          AND concept.dataset = $dataset_id
          AND related.dataset = $dataset_id
          AND edge.dataset = $dataset_id
          AND edge.id IS NOT NULL
          AND edge.review_status IN $allowed_edge_statuses
          AND NOT related.id IN $exclude_ids
          AND (
              $language IS NULL
              OR related.language = $language
          )
          AND (
              $is_verbatim IS NULL
              OR related.is_verbatim = $is_verbatim
          )
          AND (
              $is_editorial IS NULL
              OR related.is_editorial = $is_editorial
          )
          AND (
              $concept_family IS NULL
              OR concept.concept_family = $concept_family
          )
        WITH concept, edge, related
        ORDER BY concept.id ASC,
                 coalesce(edge.confidence, 0.0) DESC,
                 related.id ASC,
                 edge.id ASC
        WITH concept,
             collect({edge: edge, related: related})[0..$per_concept_limit]
                 AS kept
        UNWIND kept AS row
        WITH concept, row.edge AS edge, row.related AS related
        RETURN concept {
                   .id,
                   .canonical_label,
                   .concept_family,
                   .label_en,
                   .label_ru,
                   .label_de
               } AS concept,
               edge {
                   .id,
                   .review_status,
                   .extraction_method,
                   .confidence,
                   from_id: related.id,
                   to_id: concept.id
               } AS edge,
               related {
                   .id,
                   .text,
                   .source_id,
                   .work_id,
                   .citation_label,
                   .language,
                   .text_kind,
                   .review_status,
                   .is_verbatim,
                   .is_editorial,
                   .is_machine_generated,
                   acquisition_method: coalesce(related.acquisition_method, 'not_recorded'),
                   prepared_by: coalesce(related.prepared_by, 'not_recorded'),
                   verification_status: coalesce(related.verification_status, 'not_recorded'),
                   .verification_reference
               } AS passage
        """
        records = self._run(
            query,
            concept_ids=ordered_ids,
            dataset_id=DATASET_ID,
            allowed_edge_statuses=list(_ALLOWED_EDGE_STATUSES),
            exclude_ids=list(exclude_ids),
            language=normalized_filters.language,
            is_verbatim=normalized_filters.is_verbatim,
            is_editorial=normalized_filters.is_editorial,
            concept_family=normalized_filters.concept_family,
            per_concept_limit=per_concept_limit,
        )

        position = {concept_id: index for index, concept_id in enumerate(ordered_ids)}
        paths = [
            ConceptPassagePath(
                concept=PassageConcept(**record["concept"]),
                edge=GraphContextEdge(**record["edge"]),
                passage=GraphContextPassage(**record["passage"]),
            )
            for record in records
        ]
        paths.sort(
            key=lambda path: (
                position[path.concept.id],
                -(path.edge.confidence or 0.0),
                path.passage.id,
                path.edge.id,
            )
        )
        return paths

    def retrieve(
        self,
        query_text: str,
        *,
        concept_limit: int = 2,
        per_concept_limit: int = 5,
        filters: PassageSearchFilters | None = None,
        exclude_ids: Sequence[str] = (),
    ) -> ConceptContextResult:
        """Match the query to concepts and fetch their accepted passages."""
        normalized_query = query_text.strip()
        if not normalized_query:
            raise ValueError("query_text must not be blank.")

        matches = match_concepts(
            normalized_query,
            self.list_concepts(),
            self._aliases,
            limit=concept_limit,
        )
        if not matches:
            return ConceptContextResult(matches=(), paths=())

        paths = self.passages_for_concepts(
            [match.concept.id for match in matches],
            per_concept_limit=per_concept_limit,
            filters=filters,
            exclude_ids=exclude_ids,
        )
        return ConceptContextResult(matches=tuple(matches), paths=tuple(paths))

    def _run(self, query: str, **parameters: object) -> list[dict[str, object]]:
        try:
            with self._client.session() as session:
                return list(
                    session.run(
                        self._client.retrieval_query(query),
                        **parameters,
                    )
                )
        except Neo4jError as error:
            raise RuntimeError(
                "Unable to retrieve concept context from Neo4j."
            ) from error

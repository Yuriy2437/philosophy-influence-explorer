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
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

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


class ConceptEmbeddingProvider(Protocol):
    """The part of an embedding provider used to match concepts by meaning."""

    def embed_query(self, text: str) -> Sequence[float]:
        """Embed one query."""

    def embed_documents(
        self, texts: Sequence[str]
    ) -> Sequence[Sequence[float]]:
        """Embed several short texts."""


def concept_texts(
    concept: PassageConcept,
    aliases: Mapping[str, Sequence[str]] | None = None,
) -> list[str]:
    """Return the distinct labels and aliases that name a concept."""
    candidates = [
        concept.label_ru,
        concept.label_en,
        concept.canonical_label,
        concept.label_de,
        *(aliases or {}).get(concept.id, ()),
    ]
    seen: set[str] = set()
    texts: list[str] = []
    for candidate in candidates:
        text = (candidate or "").strip()
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            texts.append(text)
    return texts


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(
        sum(b * b for b in right)
    )
    return dot / norm if norm else 0.0


class SemanticConceptMatcher:
    """Match a query to concepts by embedding similarity.

    Every label and alias of every concept is embedded once. A concept scores
    as the best cosine similarity between the query and any of its texts, and
    matched_stems of a match holds that best text.
    """

    def __init__(
        self,
        provider: ConceptEmbeddingProvider,
        concepts: Sequence[PassageConcept],
        aliases: Mapping[str, Sequence[str]] | None = None,
        *,
        batch_size: int = 16,
        cache: MutableMapping[str, Sequence[float]] | None = None,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1.")

        entries = [
            (concept, text)
            for concept in concepts
            for text in concept_texts(concept, aliases)
        ]
        if not entries:
            raise ValueError("There are no concept labels to embed.")

        store: MutableMapping[str, Sequence[float]] = (
            cache if cache is not None else {}
        )
        missing = list(
            dict.fromkeys(text for _, text in entries if text not in store)
        )
        for start in range(0, len(missing), batch_size):
            batch = missing[start:start + batch_size]
            batch_vectors = provider.embed_documents(batch)
            if len(batch_vectors) != len(batch):
                raise RuntimeError(
                    "Embedding provider returned a different number of "
                    "vectors than concept texts."
                )
            for text, vector in zip(batch, batch_vectors, strict=True):
                store[text] = [float(x) for x in vector]
        vectors = [store[text] for _, text in entries]

        self._provider = provider
        self._entries = [
            (concept, text, tuple(float(x) for x in vector))
            for (concept, text), vector in zip(entries, vectors, strict=True)
        ]

    @property
    def text_count(self) -> int:
        """Return how many concept texts were embedded."""
        return len(self._entries)

    def rank(self, query: str) -> list[ConceptMatch]:
        """Score every concept against the query, best first."""
        query_vector = tuple(
            float(x) for x in self._provider.embed_query(query.strip())
        )
        best: dict[str, tuple[float, PassageConcept, str]] = {}
        for concept, text, vector in self._entries:
            score = _cosine(query_vector, vector)
            current = best.get(concept.id)
            if current is None or score > current[0]:
                best[concept.id] = (score, concept, text)

        ranked = [
            ConceptMatch(
                concept=concept,
                score=round(score, 4),
                matched_stems=(text,),
            )
            for score, concept, text in best.values()
        ]
        ranked.sort(key=lambda match: (-match.score, match.concept.id))
        return ranked

    def match(
        self,
        query: str,
        *,
        limit: int = 2,
        min_score: float = 0.55,
        margin: float = 0.05,
    ) -> list[ConceptMatch]:
        """Return the best concepts within margin of the top score."""
        if limit < 1:
            raise ValueError("limit must be at least 1.")

        ranked = self.rank(query)
        if not ranked:
            return []
        best = ranked[0].score
        return [
            match
            for match in ranked
            if match.score >= min_score and match.score >= best - margin
        ][:limit]


class ConceptRetriever:
    """Retrieve passages through concepts named in the query."""

    def __init__(
        self,
        *,
        client: Neo4jClient,
        aliases: Mapping[str, Sequence[str]] | None = None,
        provider: ConceptEmbeddingProvider | None = None,
        match_mode: str = "lexical",
        min_semantic_score: float = 0.55,
        semantic_margin: float = 0.05,
        embedding_batch_size: int = 16,
        embedding_cache: MutableMapping[str, Sequence[float]] | None = None,
    ) -> None:
        if match_mode not in {"lexical", "semantic"}:
            raise ValueError("match_mode must be 'lexical' or 'semantic'.")
        if match_mode == "semantic" and provider is None:
            raise ValueError("Semantic matching needs an embedding provider.")

        self._client = client
        self._aliases = aliases
        self._provider = provider
        self._match_mode = match_mode
        self._min_semantic_score = min_semantic_score
        self._semantic_margin = semantic_margin
        self._embedding_batch_size = embedding_batch_size
        self._embedding_cache = embedding_cache
        self._matcher: SemanticConceptMatcher | None = None

    def _semantic_matcher(self) -> SemanticConceptMatcher:
        if self._matcher is None:
            if self._provider is None:
                raise ValueError("Semantic matching needs an embedding provider.")
            self._matcher = SemanticConceptMatcher(
                self._provider,
                self.list_concepts(),
                self._aliases,
                batch_size=self._embedding_batch_size,
                cache=self._embedding_cache,
            )
        return self._matcher

    def prepare(self) -> int:
        """Embed the concept texts now and return how many there are."""
        if self._match_mode != "semantic":
            return 0
        return self._semantic_matcher().text_count

    def rank_concepts(self, query_text: str, *, top: int = 3) -> list[ConceptMatch]:
        """Return the best-scoring concepts by meaning, for calibration."""
        if top < 1:
            raise ValueError("top must be at least 1.")
        return self._semantic_matcher().rank(query_text)[:top]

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

        if self._match_mode == "semantic":
            matches = self._semantic_matcher().match(
                normalized_query,
                limit=concept_limit,
                min_score=self._min_semantic_score,
                margin=self._semantic_margin,
            )
        else:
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

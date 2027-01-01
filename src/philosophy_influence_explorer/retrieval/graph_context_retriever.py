"""Retrieve bounded passage context through shared curated concepts."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from neo4j.exceptions import Neo4jError

from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient
from philosophy_influence_explorer.retrieval.passage_indexer import DATASET_ID
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageConcept,
    PassageSearchFilters,
)

_ALLOWED_EDGE_STATUSES = ("reviewed", "curated")
_DEFAULT_PER_CONCEPT_LIMIT = 5


@dataclass(frozen=True)
class GraphContextEdge:
    """One directed DISCUSSES edge with its recorded annotation metadata."""

    id: str
    from_id: str
    to_id: str
    review_status: str
    extraction_method: str | None
    confidence: float | None
    relation_type: str = "DISCUSSES"


@dataclass(frozen=True)
class GraphContextPassage:
    """Related passage with provenance, without an invented vector score."""

    id: str
    text: str
    source_id: str
    work_id: str
    citation_label: str
    language: str
    text_kind: str
    review_status: str
    is_verbatim: bool
    is_editorial: bool
    is_machine_generated: bool
    acquisition_method: str = "not_recorded"
    prepared_by: str = "not_recorded"
    verification_status: str = "not_recorded"
    verification_reference: str | None = None


@dataclass(frozen=True)
class GraphContextPath:
    """A seed -> concept <- related passage path."""

    seed_id: str
    concept: PassageConcept
    seed_edge: GraphContextEdge
    related_edge: GraphContextEdge
    passage: GraphContextPassage
    also_via_concepts: tuple[str, ...] = ()


class _SeedCursor:
    """Hand out one path at a time, rotating through the seed's concepts."""

    def __init__(self, queues: list[deque[GraphContextPath]]) -> None:
        self._queues = queues
        self._index = 0

    def next_path(self, seen: set[str]) -> GraphContextPath | None:
        for _ in range(len(self._queues)):
            queue = self._queues[self._index % len(self._queues)]
            self._index += 1
            while queue:
                path = queue.popleft()
                if path.passage.id not in seen:
                    return path
        return None


def _author(passage_id: str) -> str:
    parts = passage_id.split(":")
    return parts[1] if len(parts) > 1 else passage_id


def _is_cross_author(path: GraphContextPath) -> bool:
    return _author(path.seed_id) != _author(path.passage.id)


def _path_sort_key(path: GraphContextPath) -> tuple[float, str, str, str]:
    return (
        -(path.related_edge.confidence or 0.0),
        path.passage.id,
        path.seed_edge.id,
        path.related_edge.id,
    )


def _select_paths(
    paths: list[GraphContextPath],
    seed_order: list[str],
    limit: int,
) -> list[GraphContextPath]:
    """Pick up to limit paths, fairly across seeds and then concepts.

    Seeds are served in the caller's order, one path per seed per round.
    Inside a seed the concepts rotate, and each concept alternates between
    passages by another author and passages by the same author, so neither
    one nor a single concept can fill the quota.
    Each passage is returned once; the other concepts that also reach it
    are recorded in also_via_concepts.
    """
    concepts_by_passage: dict[str, list[str]] = {}
    grouped: dict[str, dict[tuple[str, int], list[GraphContextPath]]] = {}
    for path in paths:
        known = concepts_by_passage.setdefault(path.passage.id, [])
        if path.concept.id not in known:
            known.append(path.concept.id)
        group_key = (path.concept.id, 0 if _is_cross_author(path) else 1)
        grouped.setdefault(path.seed_id, {}).setdefault(
            group_key, []
        ).append(path)

    cursors: list[_SeedCursor] = []
    for seed_id in seed_order:
        by_concept = grouped.get(seed_id)
        if not by_concept:
            continue
        queues = [
            deque(sorted(by_concept[group_key], key=_path_sort_key))
            for group_key in sorted(by_concept)
        ]
        cursors.append(_SeedCursor(queues))

    selected: list[GraphContextPath] = []
    seen: set[str] = set()
    while cursors and len(selected) < limit:
        still_active: list[_SeedCursor] = []
        for cursor in cursors:
            if len(selected) >= limit:
                break
            path = cursor.next_path(seen)
            if path is None:
                continue
            seen.add(path.passage.id)
            also_via = tuple(
                concept_id
                for concept_id in concepts_by_passage[path.passage.id]
                if concept_id != path.concept.id
            )
            selected.append(
                GraphContextPath(
                    seed_id=path.seed_id,
                    concept=path.concept,
                    seed_edge=path.seed_edge,
                    related_edge=path.related_edge,
                    passage=path.passage,
                    also_via_concepts=also_via,
                )
            )
            still_active.append(cursor)
        cursors = still_active
    return selected


class GraphContextRetriever:
    """Expand seed passages through two explicitly accepted DISCUSSES edges."""

    def __init__(self, *, client: Neo4jClient) -> None:
        self._client = client

    def expand(
        self,
        seed_ids: list[str],
        *,
        limit: int = 20,
        per_concept_limit: int = _DEFAULT_PER_CONCEPT_LIMIT,
        filters: PassageSearchFilters | None = None,
    ) -> list[GraphContextPath]:
        """Return at most limit paths, shared fairly across the seeds.

        seed_ids are served in the given order, which callers should keep
        in semantic-rank order. Each seed gets one path per round and its
        concepts rotate, so no seed or concept can fill the whole limit.
        The database returns at most per_concept_limit related passages per
        seed, concept and author group (same author as the seed or another
        author), preferring higher edge confidence. A passage is
        returned once; further concepts that reach it are listed in
        also_via_concepts.

        Seed passages are never returned as related passages: the caller
        already has them.

        Filters constrain related passages and the shared concept.
        They do not re-filter seed passages supplied by the caller.
        Edge acceptance and passage review status are separate concerns:
        only reviewed/curated edges are traversed, while passage status
        is returned unchanged. This is context retrieval, not approval
        of the retrieved text or a claim of historical influence.
        """
        if limit < 1:
            raise ValueError("limit must be at least 1.")

        if per_concept_limit < 1:
            raise ValueError("per_concept_limit must be at least 1.")

        stripped_seed_ids = [seed_id.strip() for seed_id in seed_ids]

        if any(not seed_id for seed_id in stripped_seed_ids):
            raise ValueError("seed_ids must not contain blank IDs.")

        normalized_seed_ids = list(dict.fromkeys(stripped_seed_ids))

        if not normalized_seed_ids:
            return []

        normalized_filters = (
            filters.normalized()
            if filters is not None
            else PassageSearchFilters()
        )

        query = """
        MATCH (seed:Passage)-[seed_edge:DISCUSSES]->
              (concept:Concept)<-[related_edge:DISCUSSES]-
              (related:Passage)
        WHERE seed.id IN $seed_ids
          AND seed.dataset = $dataset_id
          AND concept.dataset = $dataset_id
          AND related.dataset = $dataset_id
          AND seed_edge.dataset = $dataset_id
          AND related_edge.dataset = $dataset_id
          AND seed_edge.id IS NOT NULL
          AND related_edge.id IS NOT NULL
          AND seed_edge.review_status IN $allowed_edge_statuses
          AND related_edge.review_status IN $allowed_edge_statuses
          AND related.id <> seed.id
          AND NOT related.id IN $seed_ids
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
        WITH DISTINCT seed, concept, seed_edge, related_edge, related,
             split(related.id, ':')[1] <> split(seed.id, ':')[1] AS is_cross
        ORDER BY seed.id ASC,
                 concept.id ASC,
                 is_cross DESC,
                 coalesce(related_edge.confidence, 0.0) DESC,
                 related.id ASC,
                 seed_edge.id ASC,
                 related_edge.id ASC
        WITH seed, concept, is_cross,
             collect({
                 seed_edge: seed_edge,
                 related_edge: related_edge,
                 related: related
             })[0..$per_concept_limit] AS kept
        UNWIND kept AS row
        WITH seed, concept,
             row.seed_edge AS seed_edge,
             row.related_edge AS related_edge,
             row.related AS related
        RETURN seed.id AS seed_id,
               concept {
                   .id,
                   .canonical_label,
                   .concept_family,
                   .label_en,
                   .label_ru,
                   .label_de
               } AS concept,
               seed_edge {
                   .id,
                   .review_status,
                   .extraction_method,
                   .confidence,
                   from_id: seed.id,
                   to_id: concept.id
               } AS seed_edge,
               related_edge {
                   .id,
                   .review_status,
                   .extraction_method,
                   .confidence,
                   from_id: related.id,
                   to_id: concept.id
               } AS related_edge,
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

        try:
            with self._client.session() as session:
                records = list(
                    session.run(
                        self._client.retrieval_query(query),
                        seed_ids=normalized_seed_ids,
                        dataset_id=DATASET_ID,
                        allowed_edge_statuses=list(_ALLOWED_EDGE_STATUSES),
                        language=normalized_filters.language,
                        is_verbatim=normalized_filters.is_verbatim,
                        is_editorial=normalized_filters.is_editorial,
                        concept_family=normalized_filters.concept_family,
                        per_concept_limit=per_concept_limit,
                    )
                )
        except Neo4jError as error:
            raise RuntimeError(
                "Unable to retrieve graph context from Neo4j."
            ) from error

        paths = [
            GraphContextPath(
                seed_id=record["seed_id"],
                concept=PassageConcept(**record["concept"]),
                seed_edge=GraphContextEdge(**record["seed_edge"]),
                related_edge=GraphContextEdge(**record["related_edge"]),
                passage=GraphContextPassage(**record["passage"]),
            )
            for record in records
        ]
        return _select_paths(paths, normalized_seed_ids, limit)

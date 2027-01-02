"""Semantic retrieval of curated Passage nodes from Neo4j."""

from __future__ import annotations

from dataclasses import dataclass

from neo4j.exceptions import Neo4jError

from philosophy_influence_explorer.embeddings.base import EmbeddingProvider
from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient
from philosophy_influence_explorer.retrieval.passage_indexer import DATASET_ID
from philosophy_influence_explorer.time_budget import ExecutionBudget

_ALLOWED_EDGE_STATUSES = ("reviewed", "curated")


@dataclass(frozen=True)
class PassageConcept:
    """A Concept a retrieved Passage discusses through an accepted edge.

    Only DISCUSSES edges with a reviewed or curated status count. Candidate
    and rejected edges are neither listed nor matched by concept_family.
    """

    id: str
    canonical_label: str
    concept_family: str
    label_en: str
    label_ru: str
    label_de: str


@dataclass(frozen=True)
class PassageSearchFilters:
    """Optional graph and provenance filters for semantic passage retrieval.

    min_leaf_chars skips OCR page passages (ids containing ":leaf") whose
    trimmed text is shorter than the limit. Such pages are title pages,
    dedications and running heads, not argument. Passages that are not OCR
    pages, such as short quotations, are never affected.
    """

    concept_family: str | None = None
    language: str | None = None
    is_verbatim: bool | None = None
    is_editorial: bool | None = None
    min_leaf_chars: int | None = None

    def normalized(self) -> PassageSearchFilters:
        """Return a copy with blank string filters normalized to None."""
        if self.min_leaf_chars is not None and self.min_leaf_chars < 0:
            raise ValueError("min_leaf_chars must not be negative.")

        return PassageSearchFilters(
            concept_family=_normalize_optional_text(self.concept_family),
            language=_normalize_optional_text(self.language),
            is_verbatim=self.is_verbatim,
            is_editorial=self.is_editorial,
            min_leaf_chars=self.min_leaf_chars or None,
        )


@dataclass(frozen=True)
class RetrievedPassage:
    """One semantically retrieved curated passage and its graph provenance."""

    id: str
    text: str
    score: float
    source_id: str
    work_id: str
    citation_label: str
    language: str
    text_kind: str
    review_status: str
    is_verbatim: bool
    is_editorial: bool
    is_machine_generated: bool
    concepts: tuple[PassageConcept, ...]
    acquisition_method: str = "not_recorded"
    prepared_by: str = "not_recorded"
    verification_status: str = "not_recorded"
    verification_reference: str | None = None


class PassageRetriever:
    """Retrieve curated passages using embeddings and graph-aware filters."""

    def __init__(
        self,
        *,
        client: Neo4jClient,
        provider: EmbeddingProvider,
    ) -> None:
        self._client = client
        self._provider = provider

    def search(
        self,
        query_text: str,
        *,
        limit: int = 5,
        filters: PassageSearchFilters | None = None,
        budget: ExecutionBudget | None = None,
    ) -> list[RetrievedPassage]:
        """Embed a query and rank all eligible passages by cosine similarity."""
        normalized_query = query_text.strip()

        if not normalized_query:
            raise ValueError("query_text must not be blank.")

        if limit < 1:
            raise ValueError("limit must be at least 1.")

        normalized_filters = (
            filters.normalized()
            if filters is not None
            else PassageSearchFilters()
        )

        if budget is not None:
            budget.check()

        query_embedding = self._provider.embed_query(normalized_query)

        if budget is not None:
            budget.check()

        expected_dimensions = self._provider.model_info.dimensions
        if len(query_embedding) != expected_dimensions:
            raise RuntimeError(
                "Embedding provider returned a query vector with an "
                f"unexpected dimension: expected {expected_dimensions}, "
                f"got {len(query_embedding)}."
            )

        cypher = """
        MATCH (node:Passage)
        WHERE node.embedding IS NOT NULL
          AND node.dataset = $dataset_id
          AND node.embedding_provider = $provider
          AND node.embedding_model = $model
          AND node.embedding_dimensions = $dimensions
          AND (
              $language IS NULL
              OR node.language = $language
          )
          AND (
              $is_verbatim IS NULL
              OR node.is_verbatim = $is_verbatim
          )
          AND (
              $is_editorial IS NULL
              OR node.is_editorial = $is_editorial
          )
          AND (
              $min_leaf_chars IS NULL
              OR NOT node.id CONTAINS ':leaf'
              OR size(trim(node.text)) >= $min_leaf_chars
          )
        OPTIONAL MATCH (node)-[edge:DISCUSSES]->(concept:Concept {
            dataset: $dataset_id
        })
        WHERE edge.review_status IN $allowed_edge_statuses
        WITH node, collect(
            CASE
                WHEN concept IS NULL THEN NULL
                ELSE {
                    id: concept.id,
                    canonical_label: concept.canonical_label,
                    concept_family: concept.concept_family,
                    label_en: concept.label_en,
                    label_ru: concept.label_ru,
                    label_de: concept.label_de
                }
            END
        ) AS collected_concepts
        WITH node,
             [concept IN collected_concepts WHERE concept IS NOT NULL]
                 AS concepts
        WHERE $concept_family IS NULL
           OR ANY(
               concept IN concepts
               WHERE concept.concept_family = $concept_family
           )
        WITH node, concepts,
             vector.similarity.cosine(
                 node.embedding,
                 $query_embedding
             ) AS score
        RETURN node.id AS id,
               node.text AS text,
               score AS score,
               node.source_id AS source_id,
               node.work_id AS work_id,
               node.citation_label AS citation_label,
               node.language AS language,
               node.text_kind AS text_kind,
               node.review_status AS review_status,
               node.is_verbatim AS is_verbatim,
               node.is_editorial AS is_editorial,
               node.is_machine_generated AS is_machine_generated,
               coalesce(node.acquisition_method, 'not_recorded') AS acquisition_method,
               coalesce(node.prepared_by, 'not_recorded') AS prepared_by,
               coalesce(node.verification_status, 'not_recorded') AS verification_status,
               node.verification_reference AS verification_reference,
               concepts AS concepts
        ORDER BY score DESC, id ASC
        LIMIT $limit
        """

        # Rank first when concept-family filtering is not required.
        if normalized_filters.concept_family is None:
            cypher = """
        MATCH (node:Passage)
        WHERE node.embedding IS NOT NULL
          AND node.dataset = $dataset_id
          AND node.embedding_provider = $provider
          AND node.embedding_model = $model
          AND node.embedding_dimensions = $dimensions
          AND (
              $language IS NULL
              OR node.language = $language
          )
          AND (
              $is_verbatim IS NULL
              OR node.is_verbatim = $is_verbatim
          )
          AND (
              $is_editorial IS NULL
              OR node.is_editorial = $is_editorial
          )
          AND (
              $min_leaf_chars IS NULL
              OR NOT node.id CONTAINS ':leaf'
              OR size(trim(node.text)) >= $min_leaf_chars
          )
        WITH node,
             vector.similarity.cosine(
                 node.embedding,
                 $query_embedding
             ) AS score
        ORDER BY score DESC, node.id ASC
        LIMIT $limit
        OPTIONAL MATCH (node)-[edge:DISCUSSES]->(concept:Concept {
            dataset: $dataset_id
        })
        WHERE edge.review_status IN $allowed_edge_statuses
        WITH node, score, collect(
            CASE
                WHEN concept IS NULL THEN NULL
                ELSE {
                    id: concept.id,
                    canonical_label: concept.canonical_label,
                    concept_family: concept.concept_family,
                    label_en: concept.label_en,
                    label_ru: concept.label_ru,
                    label_de: concept.label_de
                }
            END
        ) AS collected_concepts
        WITH node, score,
             [concept IN collected_concepts WHERE concept IS NOT NULL]
                 AS concepts
        RETURN node.id AS id,
               node.text AS text,
               score AS score,
               node.source_id AS source_id,
               node.work_id AS work_id,
               node.citation_label AS citation_label,
               node.language AS language,
               node.text_kind AS text_kind,
               node.review_status AS review_status,
               node.is_verbatim AS is_verbatim,
               node.is_editorial AS is_editorial,
               node.is_machine_generated AS is_machine_generated,
               coalesce(node.acquisition_method, 'not_recorded') AS acquisition_method,
               coalesce(node.prepared_by, 'not_recorded') AS prepared_by,
               coalesce(node.verification_status, 'not_recorded') AS verification_status,
               node.verification_reference AS verification_reference,
               concepts AS concepts
        ORDER BY score DESC, id ASC
        LIMIT $limit
        """

        if budget is not None:
            budget.check()

        try:
            with self._client.session() as session:
                result = session.run(
                    self._client.retrieval_query(cypher),
                    query_embedding=query_embedding,
                    dataset_id=DATASET_ID,
                    provider=self._provider.model_info.provider,
                    model=self._provider.model_info.model,
                    dimensions=expected_dimensions,
                    language=normalized_filters.language,
                    is_verbatim=normalized_filters.is_verbatim,
                    is_editorial=normalized_filters.is_editorial,
                    concept_family=normalized_filters.concept_family,
                    min_leaf_chars=normalized_filters.min_leaf_chars,
                    allowed_edge_statuses=list(_ALLOWED_EDGE_STATUSES),
                    limit=limit,
                )
                records = list(result)
        except Neo4jError as error:
            raise RuntimeError(
                "Unable to search curated Passage embeddings in Neo4j."
            ) from error

        if budget is not None:
            budget.check()

        passages = [
            RetrievedPassage(
                id=record["id"],
                text=record["text"],
                score=float(record["score"]),
                source_id=record["source_id"],
                work_id=record["work_id"],
                citation_label=record["citation_label"],
                language=record["language"],
                text_kind=record["text_kind"],
                review_status=record["review_status"],
                is_verbatim=record["is_verbatim"],
                is_editorial=record["is_editorial"],
                is_machine_generated=record["is_machine_generated"],
                acquisition_method=record.get("acquisition_method") or "not_recorded",
                prepared_by=record.get("prepared_by") or "not_recorded",
                verification_status=record.get("verification_status") or "not_recorded",
                verification_reference=record.get("verification_reference"),
                concepts=tuple(
                    PassageConcept(
                        id=concept["id"],
                        canonical_label=concept["canonical_label"],
                        concept_family=concept["concept_family"],
                        label_en=concept["label_en"],
                        label_ru=concept["label_ru"],
                        label_de=concept["label_de"],
                    )
                    for concept in record["concepts"]
                ),
            )
            for record in records
        ]

        if budget is not None:
            budget.check()

        return passages


def _normalize_optional_text(value: str | None) -> str | None:
    """Strip optional text and treat blanks as absent filters."""
    if value is None:
        return None

    normalized_value = value.strip()
    return normalized_value or None

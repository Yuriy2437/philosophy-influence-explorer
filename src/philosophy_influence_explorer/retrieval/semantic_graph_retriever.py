"""Compose semantic passage retrieval and explicit graph context."""

from __future__ import annotations

from dataclasses import dataclass

from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptMatch,
    ConceptPassagePath,
    ConceptRetriever,
)
from philosophy_influence_explorer.retrieval.graph_context_retriever import (
    GraphContextPath,
    GraphContextRetriever,
)
from philosophy_influence_explorer.retrieval.passage_retriever import (
    PassageRetriever,
    PassageSearchFilters,
    RetrievedPassage,
)
from philosophy_influence_explorer.time_budget import ExecutionBudget


@dataclass(frozen=True)
class SemanticGraphResult:
    """Keep semantic matches separate from graph-derived context paths.

    concept_matches and concept_context are filled only when a concept
    retriever is configured. They hold the concepts the query names and the
    accepted passages of those concepts that neither the semantic matches nor
    the graph context already contain.
    """

    semantic_passages: tuple[RetrievedPassage, ...]
    graph_context: tuple[GraphContextPath, ...]
    concept_matches: tuple[ConceptMatch, ...] = ()
    concept_context: tuple[ConceptPassagePath, ...] = ()


class SemanticGraphRetriever:
    """Retrieve semantic seeds and expand them using the same filters."""

    def __init__(
        self,
        *,
        passage_retriever: PassageRetriever,
        graph_context_retriever: GraphContextRetriever,
        concept_retriever: ConceptRetriever | None = None,
    ) -> None:
        self._passage_retriever = passage_retriever
        self._graph_context_retriever = graph_context_retriever
        self._concept_retriever = concept_retriever

    def retrieve(
        self,
        query_text: str,
        *,
        limit: int = 5,
        graph_limit: int = 20,
        concept_limit: int = 2,
        concept_passage_limit: int = 5,
        filters: PassageSearchFilters | None = None,
        budget: ExecutionBudget | None = None,
    ) -> SemanticGraphResult:
        """Run semantic retrieval once, then return bounded graph paths.

        The graph limit is global across all semantic seeds.
        Graph paths are not reranked or merged into semantic matches.
        With a concept retriever, passages of the concepts named by the query
        are added separately and never repeat semantic or graph passages.
        Dependency failures propagate instead of becoming empty results.
        An optional budget is checked between execution stages.
        """
        normalized_query = query_text.strip()

        if not normalized_query:
            raise ValueError("query_text must not be blank.")

        if limit < 1:
            raise ValueError("limit must be at least 1.")

        if graph_limit < 1:
            raise ValueError("graph_limit must be at least 1.")

        if concept_limit < 1:
            raise ValueError("concept_limit must be at least 1.")

        if concept_passage_limit < 1:
            raise ValueError("concept_passage_limit must be at least 1.")

        normalized_filters = (
            filters.normalized()
            if filters is not None
            else PassageSearchFilters()
        )

        if budget is not None:
            budget.check()
            passages = self._passage_retriever.search(
                normalized_query,
                limit=limit,
                filters=normalized_filters,
                budget=budget,
            )
            budget.check()
        else:
            passages = self._passage_retriever.search(
                normalized_query,
                limit=limit,
                filters=normalized_filters,
            )

        if not passages:
            return SemanticGraphResult(
                semantic_passages=(),
                graph_context=(),
            )

        seed_ids = list(dict.fromkeys(passage.id for passage in passages))

        if budget is not None:
            budget.check()

        paths = self._graph_context_retriever.expand(
            seed_ids,
            limit=graph_limit,
            filters=normalized_filters,
        )

        concept_matches: tuple[ConceptMatch, ...] = ()
        concept_paths: tuple[ConceptPassagePath, ...] = ()

        if self._concept_retriever is not None:
            if budget is not None:
                budget.check()

            covered_ids = list(
                dict.fromkeys(
                    [*seed_ids, *(path.passage.id for path in paths)]
                )
            )
            found = self._concept_retriever.retrieve(
                normalized_query,
                concept_limit=concept_limit,
                per_concept_limit=concept_passage_limit,
                filters=normalized_filters,
                exclude_ids=covered_ids,
            )
            concept_matches = tuple(found.matches)
            concept_paths = tuple(found.paths)

        result = SemanticGraphResult(
            semantic_passages=tuple(passages),
            graph_context=tuple(paths),
            concept_matches=concept_matches,
            concept_context=concept_paths,
        )

        if budget is not None:
            budget.check()

        return result

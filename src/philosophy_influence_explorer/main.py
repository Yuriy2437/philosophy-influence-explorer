"""FastAPI application entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from philosophy_influence_explorer import __version__
from philosophy_influence_explorer.api.router import api_router
from philosophy_influence_explorer.api.routes.search_page import (
    router as search_page_router,
)
from philosophy_influence_explorer.config import Settings, get_settings
from philosophy_influence_explorer.graph.neo4j_client import Neo4jClient
from philosophy_influence_explorer.retrieval.concept_factory import (
    create_concept_retriever,
)
from philosophy_influence_explorer.retrieval.concept_retriever import (
    ConceptRetriever,
)

PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"

logger = logging.getLogger(__name__)


def build_concept_retriever(
    settings: Settings,
    client: Neo4jClient,
) -> ConceptRetriever | None:
    """Prepare concept retrieval, or disable it if startup preparation fails."""
    try:
        return create_concept_retriever(settings, client)
    except Exception:  # noqa: BLE001 - an optional feature must not stop the API
        logger.exception(
            "Concept retrieval is disabled because it could not be prepared."
        )
        return None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create and close enabled infrastructure clients."""
    settings = get_settings()
    neo4j_client: Neo4jClient | None = None

    app.state.neo4j_client = None
    app.state.neo4j_database = settings.neo4j_database
    app.state.concept_retriever = None

    try:
        if settings.neo4j_enabled:
            neo4j_client = Neo4jClient(settings)
            app.state.neo4j_client = neo4j_client
            app.state.concept_retriever = build_concept_retriever(
                settings,
                neo4j_client,
            )
        yield
    finally:
        if neo4j_client is not None:
            neo4j_client.close()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "A multilingual, source-grounded GraphRAG API for exploring "
            "philosophical concepts and intellectual influence."
        ),
        debug=settings.debug,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # Legacy GET search is available only for local development.
    app.state.allow_legacy_get_search = (
        settings.app_env.strip().lower() == "development"
    )

    app.mount(
        "/static",
        StaticFiles(directory=STATIC_DIR),
        name="static",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    app.include_router(search_page_router)

    @app.get("/", tags=["service"])
    async def root() -> dict[str, str]:
        """Return minimal service metadata."""
        return {
            "service": settings.app_name,
            "version": __version__,
            "docs": "/docs",
            "health": f"{settings.api_v1_prefix}/health",
            "database_health": f"{settings.api_v1_prefix}/health/database",
            "graph_summary": f"{settings.api_v1_prefix}/health/database/summary",
            "passage_search": f"{settings.api_v1_prefix}/passages/search",
            "search_ui": "/search",
        }

    return app


app = create_app()

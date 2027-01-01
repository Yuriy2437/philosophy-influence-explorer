"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the API and future AI infrastructure."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Philosophy Influence Explorer API"
    app_env: str = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"

    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)

    neo4j_enabled: bool = True
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_username: str = "neo4j"
    neo4j_password: SecretStr | None = None
    neo4j_database: str = "neo4j"
    neo4j_connection_timeout_seconds: float = Field(
        default=10.0,
        gt=0,
        allow_inf_nan=False,
    )
    neo4j_connection_acquisition_timeout_seconds: float = Field(
        default=20.0,
        gt=0,
        allow_inf_nan=False,
    )
    neo4j_retrieval_transaction_timeout_seconds: float = Field(
        default=10.0,
        gt=0,
        allow_inf_nan=False,
    )

    llm_provider: str = "ollama"
    llm_model: str = ""
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    ollama_base_url: str = "http://localhost:11434"
    generation_enabled: bool = False
    generation_access_token: SecretStr | None = None
    generation_model: str = Field(
        default="gemini-3.5-flash-lite",
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$",
    )
    generation_timeout_seconds: float = Field(
        default=60.0,
        gt=0,
        allow_inf_nan=False,
    )
    answer_workflow_timeout_seconds: float = Field(
        default=120.0,
        gt=0,
        allow_inf_nan=False,
    )

    embedding_provider: str = "ollama"
    embedding_model: str = "bge-m3:567m"
    embedding_dimensions: int = Field(default=1024, ge=1)
    embedding_timeout_seconds: float = Field(
        default=60.0,
        gt=0,
        allow_inf_nan=False,
    )
    embedding_batch_size: int = Field(default=4, ge=1, le=100)

    concept_retrieval_mode: Literal["off", "lexical", "semantic"] = "off"
    concept_aliases_path: str = "data/corpus/concept_aliases.csv"
    concept_embedding_cache_path: str = ""
    concept_min_semantic_score: float = Field(
        default=0.55,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )
    concept_semantic_margin: float = Field(
        default=0.05,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )

    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "philosophy-influence-explorer"

    @model_validator(mode="after")
    def validate_neo4j_configuration(self) -> Self:
        """Require credentials only when Neo4j is enabled."""
        if self.neo4j_enabled:
            if (
                self.neo4j_password is None
                or not self.neo4j_password.get_secret_value().strip()
            ):
                raise ValueError(
                    "NEO4J_PASSWORD is required when NEO4J_ENABLED=true."
                )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        """Return normalized CORS origins for FastAPI middleware."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Create and cache process-wide settings."""
    return Settings()

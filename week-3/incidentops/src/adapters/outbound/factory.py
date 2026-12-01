"""Selección del adaptador de persistencia a partir de `DATABASE_URL` (ADR-004)."""

import os
from typing import Optional

from src.adapters.outbound.postgres_repository import PostgresIncidentRepository
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.ports import IncidentRepositoryPort
from src.application.services import IncidentService

DEFAULT_DATABASE_URL = "sqlite:///:memory:"
SQLITE_PREFIX = "sqlite:///"
POSTGRES_PREFIXES = ("postgresql://", "postgres://")


def create_repository(database_url: Optional[str] = None) -> IncidentRepositoryPort:
    """`postgresql://` → PostgreSQL; `sqlite:///` o ausencia → SQLite (`:memory:` por defecto)."""
    url = (database_url or "").strip() or DEFAULT_DATABASE_URL
    if url.startswith(POSTGRES_PREFIXES):
        return PostgresIncidentRepository(url)
    if url.startswith(SQLITE_PREFIX):
        return SQLiteIncidentRepository(url[len(SQLITE_PREFIX):] or ":memory:")
    raise ValueError(f"DATABASE_URL no soportada: {url!r} (usa postgresql:// o sqlite:///)")


def create_incident_service(database_url: Optional[str] = None) -> IncidentService:
    """Raíz de composición única para todos los adaptadores primarios (REST, CLI y MCP).

    - PostgreSQL + `GEMINI_API_KEY` → repositorio PostgreSQL + `PgVectorIncidentSemanticStore`
      + `LangGraphDuplicateDetector` (respaldo heurístico interno).
    - SQLite o sin clave → `HeuristicDuplicateDetector` (comportamiento de la Semana 2).
    Sin argumento lee `DATABASE_URL` del entorno. Los SDKs de IA se importan solo si se usan.
    """
    from src.adapters.outbound.langgraph_duplicate_detector import HeuristicDuplicateDetector

    url = database_url if database_url is not None else os.getenv("DATABASE_URL")
    repository = create_repository(url)
    heuristic = HeuristicDuplicateDetector(repository)
    if isinstance(repository, PostgresIncidentRepository) and os.getenv("GEMINI_API_KEY", "").strip():
        from src.adapters.outbound.langgraph_duplicate_detector import LangGraphDuplicateDetector
        from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore

        store = PgVectorIncidentSemanticStore(repository.database_url)
        return IncidentService(
            repository,
            semantic_store=store,
            duplicate_detector=LangGraphDuplicateDetector(store, heuristic),
        )
    return IncidentService(repository, duplicate_detector=heuristic)

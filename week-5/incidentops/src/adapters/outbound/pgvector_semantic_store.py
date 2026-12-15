"""Adaptador secundario de búsqueda semántica sobre PostgreSQL + pgvector.

Implementa `IncidentSemanticSearchPort`:
- Embeddings con `gemini-embedding-001` reducidos a 768 dimensiones (Matryoshka) mediante
  `GoogleGenerativeAIEmbeddings`, inyectable para pruebas.
- Tabla `incident_embeddings` con columna `vector(768)` e índice HNSW por distancia coseno.
- Similitud = `1 - (embedding <=> query)`; filtro de estados abiertos y exclusión de un ID.
"""

import os
from typing import Any, Optional, Protocol

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from src.domain.models import OPEN_STATUSES, IncidentStatus, SimilarIncidentMatch

EMBEDDING_DIMENSIONS = 768
CONNECT_TIMEOUT_SECONDS = 3
SNIPPET_CHARS = 160


# SQL estático (Spec 007, ruff S608): los filtros opcionales son parámetros, no fragmentos concatenados.
_SEARCH_SIMILAR_SQL = """
    SELECT incident_id, title, component, status, raw_text,
           1 - (embedding <=> %(q)s::vector) AS similarity_score
    FROM incident_embeddings
    WHERE 1 - (embedding <=> %(q)s::vector) >= %(min_sim)s
      AND (NOT %(only_open)s OR status = ANY(%(open)s))
      AND (%(exclude)s::text IS NULL OR incident_id <> %(exclude)s)
    ORDER BY embedding <=> %(q)s::vector
    LIMIT %(limit)s
"""

class EmbeddingsProvider(Protocol):
    def embed_query(self, text: str) -> list[float]: ...


def default_embeddings() -> EmbeddingsProvider:
    """`GoogleGenerativeAIEmbeddings` configurado desde el entorno (`GEMINI_*`)."""
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(
        model=os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"),
        google_api_key=os.getenv("GEMINI_API_KEY"),
        output_dimensionality=EMBEDDING_DIMENSIONS,
    )


class PgVectorIncidentSemanticStore:
    """Índice semántico de incidentes en pgvector."""

    def __init__(self, dsn: str, embeddings: Optional[EmbeddingsProvider] = None) -> None:
        self.dsn = dsn
        self._embeddings = embeddings
        self._schema_ready = False

    @property
    def embeddings(self) -> EmbeddingsProvider:
        if self._embeddings is None:
            self._embeddings = default_embeddings()
        return self._embeddings

    def _connect(self) -> psycopg.Connection:
        conn = psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=CONNECT_TIMEOUT_SECONDS)
        if not self._schema_ready:
            # La extensión debe existir (y confirmarse) ANTES de registrar el tipo `vector`.
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            conn.commit()
        register_vector(conn)
        if not self._schema_ready:
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS incident_embeddings (
                    incident_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    component TEXT NOT NULL,
                    status TEXT NOT NULL,
                    embedding vector({EMBEDDING_DIMENSIONS}) NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_incident_embeddings_hnsw "
                "ON incident_embeddings USING hnsw (embedding vector_cosine_ops)"
            )
            conn.commit()
            self._schema_ready = True
        return conn

    def _embed(self, text: str) -> list[float]:
        vector = self.embeddings.embed_query(text)
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"El embedding tiene {len(vector)} dimensiones; se esperaban {EMBEDDING_DIMENSIONS}."
            )
        return vector

    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: IncidentStatus
    ) -> None:
        embedding = Vector(self._embed(f"{title}\n{raw_text}"))
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO incident_embeddings
                    (incident_id, title, raw_text, component, status, embedding)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (incident_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    raw_text = EXCLUDED.raw_text,
                    component = EXCLUDED.component,
                    status = EXCLUDED.status,
                    embedding = EXCLUDED.embedding
                """,
                (incident_id, title, raw_text, component, status, embedding),
            )

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        params: dict[str, Any] = {
            "q": Vector(self._embed(query_text)),
            "min_sim": min_similarity,
            "limit": limit,
            "only_open": only_open,
            "open": list(OPEN_STATUSES),
            "exclude": exclude_incident_id or None,
        }
        with self._connect() as conn:
            rows = conn.execute(_SEARCH_SIMILAR_SQL, params).fetchall()
        return [
            SimilarIncidentMatch(
                incident_id=row["incident_id"],
                title=row["title"],
                component=row["component"],
                status=row["status"],
                similarity_score=round(float(row["similarity_score"]), 4),
                snippet=row["raw_text"][:SNIPPET_CHARS],
            )
            for row in rows
        ]

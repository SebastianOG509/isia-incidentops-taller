"""Dobles de prueba deterministas y 100 % offline para los agentes de la Semana 3.

- `concept_embedding`: "embedding" falso que proyecta el texto sobre conceptos de negocio, de
  modo que paráfrasis (pagos/cobros/checkout) queden cerca sin depender de palabras exactas.
- `InMemorySemanticStore`: implementa `IncidentSemanticSearchPort` con similitud coseno en Python.
- `FakeStructuredLLM`: imita `llm.with_structured_output(Schema).invoke(prompt)` y cuenta llamadas.
"""

import math
import unicodedata
from typing import Any, Callable, Optional

from src.domain.models import OPEN_STATUSES, SimilarIncidentMatch

CONCEPTS: dict[str, tuple[str, ...]] = {
    "payments": ("pago", "cobr", "tarjeta", "compra", "checkout", "pasarela", "gateway",
                 "factura", "carrito"),
    "outage": ("502", "caid", "cayo", "no pueden", "no logran", "falla", "fallo", "ningun"),
    "redis": ("redis", "cache"),
    "memory": ("memoria", "llena"),
    "session": ("sesion", "token", "jwt"),
    "pool": ("pool", "conexion", "timeout"),
    "account": ("cuenta", "usuario", "bloquead", "intentos"),
    "tenant": ("tenant", "otra empresa", "otras empresas", "otro cliente"),
    "data": ("documento", "pdf", "factura"),
    "notifications": ("webhook", "notificac", "oauth", "integracion"),
}


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def concept_embedding(text: str) -> list[float]:
    normalized = _normalize(text)
    return [float(sum(normalized.count(term) for term in terms)) for terms in CONCEPTS.values()]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


class InMemorySemanticStore:
    """Implementación en memoria de `IncidentSemanticSearchPort`."""

    def __init__(self, fail: bool = False) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.fail = fail
        self.searches: list[dict[str, Any]] = []

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        self.rows[incident_id] = {
            "title": title, "raw_text": raw_text, "component": component, "status": status,
            "embedding": concept_embedding(f"{title}\n{raw_text}"),
        }

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        self.searches.append(
            {"query": query_text, "limit": limit, "only_open": only_open,
             "exclude": exclude_incident_id, "min_similarity": min_similarity}
        )
        if self.fail:
            raise ConnectionError("pgvector no disponible (doble de prueba)")
        query = concept_embedding(query_text)
        matches = []
        for incident_id, row in self.rows.items():
            if incident_id == exclude_incident_id:
                continue
            if only_open and row["status"] not in OPEN_STATUSES:
                continue
            score = cosine(query, row["embedding"])
            if score >= min_similarity:
                matches.append(SimilarIncidentMatch(
                    incident_id, row["title"], row["component"], row["status"],
                    round(score, 4), row["raw_text"][:160],
                ))
        matches.sort(key=lambda m: m.similarity_score, reverse=True)
        return matches[:limit]


class _StructuredRunnable:
    def __init__(self, owner: "FakeStructuredLLM", schema: type) -> None:
        self.owner, self.schema = owner, schema

    def invoke(self, prompt: Any) -> Any:
        if isinstance(prompt, (list, tuple)):  # mensajes de LangChain (System/Human) → texto plano
            prompt = "\n".join(str(getattr(message, "content", message)) for message in prompt)
        self.owner.calls.append(str(prompt))
        if self.owner.error is not None:
            raise self.owner.error
        return self.schema(**self.owner.responder(self.owner.calls[-1]))


class FakeStructuredLLM:
    """LLM falso: `responder(prompt) -> dict` con los campos del esquema de salida."""

    def __init__(
        self,
        responder: Optional[Callable[[str], dict]] = None,
        error: Optional[Exception] = None,
    ) -> None:
        self.responder = responder or (lambda prompt: {})
        self.error = error
        self.calls: list[str] = []

    def with_structured_output(self, schema: type) -> _StructuredRunnable:
        return _StructuredRunnable(self, schema)

    def factory(self) -> "FakeStructuredLLM":
        return self

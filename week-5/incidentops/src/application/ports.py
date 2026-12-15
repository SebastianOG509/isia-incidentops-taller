"""Puertos secundarios (driven ports) de IncidentOps.

Los adaptadores de `src/adapters/outbound/` los implementan por tipado estructural (Protocol),
sin heredar de ellos.
"""

from typing import Optional, Protocol, runtime_checkable

from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    SimilarIncidentMatch,
    TriageResult,
)


@runtime_checkable
class IncidentRepositoryPort(Protocol):
    """Contrato de persistencia de incidentes."""

    def save_incident(self, incident: Incident) -> None:
        """Inserta o actualiza un incidente (upsert por `incident_id`)."""
        ...

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        """Devuelve el incidente o `None` si no existe."""
        ...

    def find_open_duplicates(
        self, duplicate_group_key: str, exclude_incident_id: Optional[str] = None
    ) -> list[Incident]:
        """Incidentes abiertos (`OPEN_STATUSES`) con la misma clave, excluyendo un ID."""
        ...

    def list_active_incidents(self, component: Optional[str] = None) -> list[Incident]:
        """Incidentes `OPEN`/`IN_PROGRESS`, opcionalmente filtrados por componente."""
        ...

    def check_health(self) -> bool:
        """Ejecuta una consulta real (`SELECT 1`); `False` ante cualquier fallo de conectividad."""
        ...


@runtime_checkable
class IncidentSemanticSearchPort(Protocol):
    """Índice semántico de incidentes (embeddings + similitud coseno)."""

    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: IncidentStatus
    ) -> None:
        """Calcula el embedding del incidente y lo inserta o actualiza en el índice."""
        ...

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        """Incidentes más similares al texto, ordenados por similitud descendente."""
        ...


@runtime_checkable
class DuplicateDetectorPort(Protocol):
    """Estrategia de detección de duplicados abiertos para un incidente nuevo."""

    def detect_open_duplicates(
        self, incident_id: str, title: str, raw_text: str, duplicate_group_key: str
    ) -> DuplicateDetectionResult:
        """Decide si el incidente duplica a otros abiertos y cuáles."""
        ...


@runtime_checkable
class TriageClassifierPort(Protocol):
    """Clasificador de triaje (motor de reglas o agente con IA con respaldo determinista)."""

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Devuelve severidad, componente, equipo, clave, estrategia e incidentes de referencia."""
        ...

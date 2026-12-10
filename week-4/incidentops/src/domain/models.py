"""Entidades de dominio y tipos de datos para IncidentOps."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Optional, get_args

SeverityLevel = Literal["P0", "P1", "P2", "P3"]
IncidentStatus = Literal["OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED", "RESOLVED"]
TeamName = Literal["Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"]

SEVERITIES: tuple[str, ...] = get_args(SeverityLevel)
TEAMS: tuple[str, ...] = get_args(TeamName)

INCIDENT_STATUSES: tuple[str, ...] = ("OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED", "RESOLVED")
# Estados "abiertos" para la detección de duplicados (Hito 003).
OPEN_STATUSES: tuple[str, ...] = ("OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED")


@dataclass(frozen=True)
class SLARule:
    """Define el acuerdo de nivel de servicio (SLA) para un nivel de severidad."""

    severity: SeverityLevel
    max_resolution_minutes: int
    operates_24x7: bool
    escalation_threshold_ratio: float = 0.75


@dataclass
class Incident:
    """Representa un incidente registrado en la plataforma IncidentOps."""

    incident_id: str
    title: str
    component: str
    severity: SeverityLevel
    status: IncidentStatus
    created_at: datetime
    resolved_at: Optional[datetime] = None
    recommended_team: Optional[TeamName] = None
    duplicate_group_key: Optional[str] = None


@dataclass(frozen=True)
class SLAEvaluation:
    """Resultado determinista de la evaluación de SLA de un incidente."""

    incident_id: str
    severity: SeverityLevel
    elapsed_minutes: int
    allowed_minutes: int
    remaining_minutes: int
    is_breached: bool
    requires_escalation: bool


@dataclass(frozen=True)
class TriageResult:
    """Resultado estructurado producido por el clasificador de triaje con IA."""

    incident_id: str
    severity: SeverityLevel
    component: str
    recommended_team: TeamName
    duplicate_group_key: str
    rationale: str
    consistency_ratio: float = 1.0
    # Semana 3 (ADR-005): qué clasificador produjo el resultado e incidentes usados como referencia.
    strategy: str = "heuristic"
    similar_incident_ids: tuple[str, ...] = ()


# --- Semana 3: búsqueda semántica y detección de duplicados --------------------------
@dataclass(frozen=True)
class SimilarIncidentMatch:
    """Incidente recuperado por similitud semántica (coseno) frente a un texto de consulta."""

    incident_id: str
    title: str
    component: str
    status: IncidentStatus
    similarity_score: float
    snippet: str


@dataclass(frozen=True)
class DuplicateDetectionResult:
    """Decisión de duplicado abierto y la estrategia que la produjo."""

    is_duplicate: bool
    duplicate_of: list[str]
    strategy: str
    rationale: str
    candidate_ids: list[str]

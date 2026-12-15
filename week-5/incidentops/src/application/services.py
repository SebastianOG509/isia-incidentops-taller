"""Casos de uso compartidos de IncidentOps.

Todos los adaptadores primarios (API REST, CLI y futuros como MCP) invocan estos métodos;
ninguna regla de negocio vive fuera de `src.domain`.
"""

import sys
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from src.application.ports import (
    DuplicateDetectorPort,
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
    TriageClassifierPort,
)
from src.domain.models import (
    INCIDENT_STATUSES,
    Incident,
    SimilarIncidentMatch,
    SLAEvaluation,
    TriageResult,
)
from src.domain.sla_calculator import evaluate_sla_status, normalize_timestamp, now_local
from src.domain.triage_rules import classify_incident_report


class ValidationError(ValueError):
    """Entrada de negocio inválida."""


class IncidentNotFoundError(LookupError):
    """El incidente solicitado no existe."""


class IncidentAlreadyExistsError(ValueError):
    """Se intentó registrar un identificador que ya existe."""


class SemanticSearchUnavailableError(RuntimeError):
    """El índice semántico no está configurado o no responde."""


@dataclass(frozen=True)
class IncidentSummaryItem:
    incident: Incident
    evaluation: SLAEvaluation


@dataclass(frozen=True)
class ActiveIncidentsSummary:
    total_active: int
    breached_count: int
    incidents: list[IncidentSummaryItem]


@dataclass(frozen=True)
class IncidentRegistration:
    incident: Incident
    triage: TriageResult
    is_duplicate: bool
    duplicate_of: list[str]
    duplicate_strategy: str = "heuristic"


# Límites de tamaño (Spec 007, V4): se validan en el caso de uso para que REST, CLI y MCP tengan paridad.
MAX_INCIDENT_ID_CHARS = 64
MAX_TITLE_CHARS = 200
MAX_RAW_TEXT_CHARS = 4000


def _require_text(value: Optional[str], field_name: str, max_chars: Optional[int] = None) -> str:
    if value is None or not value.strip():
        raise ValidationError(f"El campo '{field_name}' es obligatorio y no puede estar vacío.")
    clean = value.strip()
    if max_chars is not None and len(clean) > max_chars:
        raise ValidationError(
            f"El campo '{field_name}' supera el máximo de {max_chars} caracteres ({len(clean)})."
        )
    return clean


def _generate_incident_id() -> str:
    return f"INC-{uuid.uuid4().hex[:8].upper()}"


class IncidentService:
    """Fachada de casos de uso de incidentes."""

    def __init__(
        self,
        repository: IncidentRepositoryPort,
        semantic_store: Optional[IncidentSemanticSearchPort] = None,
        duplicate_detector: Optional[DuplicateDetectorPort] = None,
        triage_classifier: Optional[TriageClassifierPort] = None,
    ) -> None:
        self.repository = repository
        self.semantic_store = semantic_store
        self.duplicate_detector = duplicate_detector
        self.triage_classifier = triage_classifier

    def _classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasificador inyectado (ADR-005) o, si no hay, el motor determinista del dominio."""
        if self.triage_classifier is not None:
            return self.triage_classifier.classify(incident_id, raw_text)
        return classify_incident_report(incident_id, raw_text)

    # --- Hito 001 -----------------------------------------------------------------
    def triage_incident(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasifica un reporte sin persistirlo."""
        clean_id = _require_text(incident_id, "incident_id", MAX_INCIDENT_ID_CHARS)
        clean_text = _require_text(raw_text, "raw_text", MAX_RAW_TEXT_CHARS)
        return self._classify(clean_id, clean_text)

    # --- Hito 002 -----------------------------------------------------------------
    def get_active_incidents_summary(
        self,
        component_filter: Optional[str] = None,
        reference_time: Optional[datetime] = None,
    ) -> ActiveIncidentsSummary:
        """Resume los incidentes OPEN/IN_PROGRESS con su evaluación de SLA."""
        reference = reference_time or now_local()
        component = component_filter.strip() if component_filter else None
        items = [
            IncidentSummaryItem(incident, evaluate_sla_status(incident, reference))
            for incident in self.repository.list_active_incidents(component or None)
        ]
        return ActiveIncidentsSummary(
            total_active=len(items),
            breached_count=sum(1 for item in items if item.evaluation.is_breached),
            incidents=items,
        )

    # --- Hito 003 -----------------------------------------------------------------
    def create_incident(
        self,
        title: str,
        raw_text: str,
        incident_id: Optional[str] = None,
        created_at: Optional[datetime] = None,
        status: Optional[str] = None,
    ) -> IncidentRegistration:
        """Registra un incidente clasificado y detecta equivalentes abiertos."""
        clean_title = _require_text(title, "title", MAX_TITLE_CHARS)
        clean_text = _require_text(raw_text, "raw_text", MAX_RAW_TEXT_CHARS)
        clean_id = (
            _require_text(incident_id, "incident_id", MAX_INCIDENT_ID_CHARS)
            if incident_id is not None
            else _generate_incident_id()
        )
        clean_status = status or "OPEN"
        if clean_status not in INCIDENT_STATUSES:
            raise ValidationError(
                f"Estado inválido {clean_status!r}; válidos: {', '.join(INCIDENT_STATUSES)}."
            )
        if self.repository.get_incident(clean_id) is not None:
            raise IncidentAlreadyExistsError(f"El incidente {clean_id} ya existe.")

        triage = self._classify(clean_id, clean_text)
        incident = Incident(
            incident_id=clean_id,
            title=clean_title,
            component=triage.component,
            severity=triage.severity,
            status=clean_status,
            created_at=normalize_timestamp(created_at) if created_at else now_local(),
            recommended_team=triage.recommended_team,
            duplicate_group_key=triage.duplicate_group_key,
        )
        if self.duplicate_detector is not None:
            detection = self.duplicate_detector.detect_open_duplicates(
                clean_id, clean_title, clean_text, triage.duplicate_group_key
            )
            duplicate_ids, strategy = list(detection.duplicate_of), detection.strategy
        else:  # comportamiento de la Semana 2
            duplicates = self.repository.find_open_duplicates(
                triage.duplicate_group_key, exclude_incident_id=clean_id
            )
            duplicate_ids, strategy = [dup.incident_id for dup in duplicates], "heuristic"
        self.repository.save_incident(incident)
        self._index(incident, clean_text)
        return IncidentRegistration(
            incident=incident,
            triage=triage,
            is_duplicate=bool(duplicate_ids),
            duplicate_of=duplicate_ids,
            duplicate_strategy=strategy,
        )

    def _index(self, incident: Incident, raw_text: str) -> None:
        """Indexa en el store semántico; un fallo (cuota/red) no aborta el registro."""
        if self.semantic_store is None:
            return
        try:
            self.semantic_store.index_incident(
                incident.incident_id, incident.title, raw_text, incident.component, incident.status
            )
        except Exception as exc:
            print(
                f"[incidentops] aviso: no se indexó {incident.incident_id} en el store semántico: {exc}",
                file=sys.stderr,
            )

    def search_similar_incidents(
        self, query: str, limit: int = 5, only_open: bool = True
    ) -> list[SimilarIncidentMatch]:
        """Busca incidentes registrados semánticamente similares a un texto libre."""
        clean_query = _require_text(query, "query", MAX_RAW_TEXT_CHARS)
        if limit <= 0:
            raise ValidationError("El campo 'limit' debe ser mayor que 0.")
        if self.semantic_store is None:
            raise SemanticSearchUnavailableError(
                "La búsqueda semántica no está configurada (requiere PostgreSQL con pgvector y GEMINI_API_KEY)."
            )
        try:
            return self.semantic_store.search_similar(clean_query, limit=limit, only_open=only_open)
        except Exception as exc:
            raise SemanticSearchUnavailableError(f"El store semántico no respondió: {exc}") from exc

    def evaluate_incident_sla(
        self, incident_id: str, reference_time: Optional[datetime] = None
    ) -> SLAEvaluation:
        """Audita el SLA de un incidente registrado en un instante de referencia."""
        incident = self.repository.get_incident(_require_text(incident_id, "incident_id"))
        if incident is None:
            raise IncidentNotFoundError(f"El incidente {incident_id} no existe.")
        try:
            return evaluate_sla_status(incident, reference_time or now_local())
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    # --- Hito 004 -----------------------------------------------------------------
    def check_health(self) -> bool:
        """Verifica conectividad real con la persistencia configurada."""
        try:
            return bool(self.repository.check_health())
        except Exception:  # un fallo del adaptador nunca debe convertirse en un 500
            return False

"""DTOs Pydantic v2 del adaptador REST."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

# Espejo de los límites del caso de uso (Spec 007): el contrato OpenAPI los declara y Pydantic responde 422.
MAX_INCIDENT_ID_CHARS = 64
MAX_TITLE_CHARS = 200
MAX_RAW_TEXT_CHARS = 4000


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("no puede estar vacío ni contener solo espacios")
    return value.strip()


class TriageRequest(BaseModel):
    incident_id: str = Field(max_length=MAX_INCIDENT_ID_CHARS)
    raw_text: str = Field(max_length=MAX_RAW_TEXT_CHARS)

    validate_not_blank = field_validator("incident_id", "raw_text")(_not_blank)


class TriageResponse(BaseModel):
    incident_id: str
    severity: str
    component: str
    recommended_team: str
    duplicate_group_key: str
    rationale: str
    consistency_ratio: float
    strategy: str = "heuristic"
    similar_incident_ids: list[str] = []


class ActiveIncidentItem(BaseModel):
    incident_id: str
    title: str
    component: str
    severity: str
    status: str
    elapsed_minutes: int
    allowed_minutes: int
    is_breached: bool
    requires_escalation: bool


class ActiveIncidentsSummaryResponse(BaseModel):
    total_active: int
    breached_count: int
    incidents: list[ActiveIncidentItem]


IncidentStatusName = Literal["OPEN", "IN_PROGRESS", "ESCALATION_REQUIRED", "RESOLVED"]


class CreateIncidentRequest(BaseModel):
    title: str = Field(max_length=MAX_TITLE_CHARS)
    raw_text: str = Field(max_length=MAX_RAW_TEXT_CHARS)
    incident_id: Optional[str] = Field(default=None, max_length=MAX_INCIDENT_ID_CHARS)
    created_at: Optional[datetime] = None
    status: IncidentStatusName = "OPEN"

    validate_not_blank = field_validator("title", "raw_text")(_not_blank)

    @field_validator("incident_id")
    @classmethod
    def validate_incident_id(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else _not_blank(value)


class IncidentCreatedResponse(BaseModel):
    incident_id: str
    title: str
    status: str
    created_at: datetime
    severity: str
    component: str
    recommended_team: str
    duplicate_group_key: str
    rationale: str
    triage_strategy: str = "heuristic"
    similar_incident_ids: list[str] = []
    is_duplicate: bool
    duplicate_of: list[str]
    duplicate_strategy: str = "heuristic"


class SLAEvaluationResponse(BaseModel):
    incident_id: str
    severity: str
    elapsed_minutes: int
    allowed_minutes: int
    remaining_minutes: int
    is_breached: bool
    requires_escalation: bool


class HealthResponse(BaseModel):
    status: Literal["ok", "error"]
    database: Literal["connected", "unavailable"]

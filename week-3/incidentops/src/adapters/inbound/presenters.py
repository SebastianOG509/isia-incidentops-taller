"""Serialización compartida por los adaptadores primarios (garantiza paridad REST/CLI)."""

from dataclasses import asdict

from src.application.services import ActiveIncidentsSummary, IncidentRegistration
from src.domain.models import SimilarIncidentMatch, SLAEvaluation, TriageResult


def summary_to_dict(summary: ActiveIncidentsSummary) -> dict:
    return {
        "total_active": summary.total_active,
        "breached_count": summary.breached_count,
        "incidents": [
            {
                "incident_id": item.incident.incident_id,
                "title": item.incident.title,
                "component": item.incident.component,
                "severity": item.incident.severity,
                "status": item.incident.status,
                "elapsed_minutes": item.evaluation.elapsed_minutes,
                "allowed_minutes": item.evaluation.allowed_minutes,
                "is_breached": item.evaluation.is_breached,
                "requires_escalation": item.evaluation.requires_escalation,
            }
            for item in summary.incidents
        ],
    }


def registration_to_dict(registration: IncidentRegistration) -> dict:
    incident, triage = registration.incident, registration.triage
    return {
        "incident_id": incident.incident_id,
        "title": incident.title,
        "status": incident.status,
        "created_at": incident.created_at.isoformat(),
        "severity": triage.severity,
        "component": triage.component,
        "recommended_team": triage.recommended_team,
        "duplicate_group_key": triage.duplicate_group_key,
        "rationale": triage.rationale,
        "triage_strategy": triage.strategy,
        "similar_incident_ids": list(triage.similar_incident_ids),
        "is_duplicate": registration.is_duplicate,
        "duplicate_of": list(registration.duplicate_of),
        "duplicate_strategy": registration.duplicate_strategy,
    }


def sla_to_dict(evaluation: SLAEvaluation) -> dict:
    return asdict(evaluation)


def health_to_dict(healthy: bool) -> dict:
    if healthy:
        return {"status": "ok", "database": "connected"}
    return {"status": "error", "database": "unavailable"}


def triage_to_dict(result: TriageResult) -> dict:
    payload = asdict(result)
    payload["similar_incident_ids"] = list(result.similar_incident_ids)
    return payload


def similar_to_dict(matches: list[SimilarIncidentMatch]) -> dict:
    return {"total": len(matches), "results": [asdict(match) for match in matches]}

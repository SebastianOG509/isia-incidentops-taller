"""Adaptador primario REST (FastAPI). Solo traduce HTTP <-> IncidentService.

Semana 5 (Spec 007, V4):
- Autenticación opcional por cabecera `X-API-Key` contra `INCIDENTOPS_API_KEY` (comparación en tiempo
  constante con `hmac.compare_digest`). Variable vacía → API abierta (compatibilidad de desarrollo local).
  `/health` es siempre público para los healthchecks del orquestador.
- Toda excepción no controlada responde 500 con un mensaje genérico (sin trazas ni cadenas de conexión).
"""

import hmac
import os
import sys
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from src.adapters.inbound.api.schemas import (
    ActiveIncidentsSummaryResponse,
    CreateIncidentRequest,
    HealthResponse,
    IncidentCreatedResponse,
    SLAEvaluationResponse,
    TriageRequest,
    TriageResponse,
)
from src.adapters.inbound.presenters import (
    health_to_dict,
    registration_to_dict,
    sla_to_dict,
    summary_to_dict,
    triage_to_dict,
)
from src.adapters.outbound.factory import create_incident_service
from src.application.services import (
    IncidentAlreadyExistsError,
    IncidentNotFoundError,
    IncidentService,
    ValidationError,
)


API_KEY_ENV = "INCIDENTOPS_API_KEY"
GENERIC_500_MESSAGE = "Error interno inesperado al procesar la solicitud."


def build_default_service() -> IncidentService:
    return create_incident_service()


def _verify_optional_api_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    """Exige `X-API-Key` solo si `INCIDENTOPS_API_KEY` tiene valor; compara en tiempo constante."""
    expected = os.getenv(API_KEY_ENV, "")
    if not expected:
        return
    if x_api_key is None or not hmac.compare_digest(x_api_key.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=401,
            detail="API key ausente o inválida (cabecera X-API-Key).",
            headers={"WWW-Authenticate": "ApiKey"},
        )


def create_app(service: Optional[IncidentService] = None) -> FastAPI:
    service = service or build_default_service()
    app = FastAPI(title="IncidentOps API", version="0.3.0")
    router = APIRouter(
        dependencies=[Depends(_verify_optional_api_key)],
        responses={401: {"description": "API key ausente o inválida"}},
    )

    @app.exception_handler(Exception)
    async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        # El detalle va solo al log del servidor; el cliente recibe un mensaje genérico.
        print(f"[incidentops-api] error no controlado en {request.url.path}: {type(exc).__name__}", file=sys.stderr)
        return JSONResponse(status_code=500, content={"detail": GENERIC_500_MESSAGE})

    @router.post("/api/v1/incidents/triage", response_model=TriageResponse)
    def triage(request: TriageRequest) -> TriageResponse:
        try:
            result = service.triage_incident(request.incident_id, request.raw_text)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return TriageResponse(**triage_to_dict(result))

    @router.get("/api/v1/incidents/summary", response_model=ActiveIncidentsSummaryResponse)
    def summary(
        component: Optional[str] = None, reference_time: Optional[datetime] = None
    ) -> ActiveIncidentsSummaryResponse:
        result = service.get_active_incidents_summary(component, reference_time)
        return ActiveIncidentsSummaryResponse(**summary_to_dict(result))

    @router.post(
        "/api/v1/incidents",
        response_model=IncidentCreatedResponse,
        status_code=201,
        responses={409: {"description": "El incidente ya existe"}},
    )
    def create_incident(request: CreateIncidentRequest) -> IncidentCreatedResponse:
        try:
            registration = service.create_incident(
                title=request.title,
                raw_text=request.raw_text,
                incident_id=request.incident_id,
                created_at=request.created_at,
                status=request.status,
            )
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except IncidentAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return IncidentCreatedResponse(**registration_to_dict(registration))

    @router.get(
        "/api/v1/incidents/{incident_id}/sla",
        response_model=SLAEvaluationResponse,
        responses={404: {"description": "El incidente no existe"}},
    )
    def incident_sla(
        incident_id: str, reference_time: Optional[datetime] = None
    ) -> SLAEvaluationResponse:
        try:
            evaluation = service.evaluate_incident_sla(incident_id, reference_time)
        except IncidentNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return SLAEvaluationResponse(**sla_to_dict(evaluation))

    app.include_router(router)

    @app.get(
        "/health",
        response_model=HealthResponse,
        responses={503: {"model": HealthResponse, "description": "Base de datos no disponible"}},
    )
    def health(response: Response) -> HealthResponse:
        healthy = service.check_health()
        if not healthy:
            response.status_code = 503
        return HealthResponse(**health_to_dict(healthy))

    return app


app = create_app()

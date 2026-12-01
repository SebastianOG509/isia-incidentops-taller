"""Pruebas de aceptación de specs/005-langgraph-triage-agent/spec.md.

100 % offline: índice semántico en memoria (`InMemorySemanticStore`) y LLM falso determinista
(`FakeStructuredLLM`); sin red, sin Docker y sin Google AI.
"""

import json
import re

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from src.adapters.inbound import cli as cli_module
from src.adapters.inbound import mcp_server
from src.adapters.inbound.api.app import create_app
from src.adapters.outbound.factory import create_incident_service, create_repository
from src.adapters.outbound.langgraph_duplicate_detector import default_llm
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.application.ports import TriageClassifierPort
from src.application.services import IncidentService, ValidationError
from src.domain.models import Incident
from tests.fakes import FakeStructuredLLM, InMemorySemanticStore

CHECKOUT_DOWN = (
    "Los usuarios no logran finalizar compras con tarjeta en el checkout de la tienda web; "
    "toda la facturación está caída desde hace 15 minutos."
)
RETAIL_CART = "Sigue fallando el cobro en carrito para clientes retail, mismo síntoma en checkout."
PAYMENTS_502 = "El gateway de pagos devuelve HTTP 502 Bad Gateway en todas las transacciones con tarjeta."


def understanding_llm(prompt: str) -> dict:
    """LLM falso que 'entiende' cobros/checkout y reutiliza la clave del historial si la ve."""
    report = prompt.rsplit("):\n", 1)[-1].lower()
    history_key = re.search(r"clave (payments-gateway:[a-z0-9-]+)", prompt)
    if any(term in report for term in ("pago", "cobro", "compras", "checkout", "factura")):
        return {
            "severity": "P0",
            "component": "payments-gateway",
            "recommended_team": "Backend-Core",
            "duplicate_group_key": history_key.group(1) if history_key else "payments-gateway:checkout-outage",
            "rationale": "Nadie puede completar pagos: caída total del flujo de cobro.",
        }
    return {
        "severity": "P2", "component": "auth-identity", "recommended_team": "Security-IAM",
        "duplicate_group_key": "auth-identity:account-locked", "rationale": "Un solo usuario.",
    }


def agent_service(llm: FakeStructuredLLM, store: InMemorySemanticStore | None = None):
    repository = create_repository("sqlite:///:memory:")
    store = store if store is not None else InMemorySemanticStore()
    agent = LangGraphTriageAgent(
        store, RuleBasedTriageClassifier("heuristic_fallback"), repository, llm_factory=llm.factory
    )
    return IncidentService(repository, semantic_store=store, triage_classifier=agent), store


def register(service: IncidentService, incident_id: str, title: str, raw_text: str, status="OPEN"):
    """Given: registra e indexa un incidente histórico con la clasificación del dominio."""
    from src.domain.triage_rules import classify_incident_report
    from src.domain.sla_calculator import now_local

    triage = classify_incident_report(incident_id, raw_text)
    service.repository.save_incident(Incident(
        incident_id, title, triage.component, triage.severity, status, now_local(),
        recommended_team=triage.recommended_team, duplicate_group_key=triage.duplicate_group_key,
    ))
    service.semantic_store.index_incident(incident_id, title, raw_text, triage.component, status)


# --- Escenario 1 -------------------------------------------------------------------------
def test_bdd_escenario_1_triaje_agentico_de_reporte_parafraseado():
    llm = FakeStructuredLLM(understanding_llm)
    service, _ = agent_service(llm)

    result = service.triage_incident("INC-5001", CHECKOUT_DOWN)

    assert (result.severity, result.component, result.recommended_team) == (
        "P0", "payments-gateway", "Backend-Core",
    )
    assert result.strategy == "langgraph_agent"
    assert len(llm.calls) == 1
    assert result.duplicate_group_key == "payments-gateway:checkout-outage"


def test_motor_de_reglas_falla_ese_mismo_reporte():
    """Línea base: el clasificador determinista no entiende la paráfrasis."""
    baseline = RuleBasedTriageClassifier().classify("INC-5001", CHECKOUT_DOWN)
    assert baseline.duplicate_group_key == "reporting-api:unclassified"


# --- Escenario 2 -------------------------------------------------------------------------
def test_bdd_escenario_2_enriquecimiento_con_historial_similar():
    llm = FakeStructuredLLM(understanding_llm)
    service, store = agent_service(llm)
    register(service, "INC-H1", "Caída de la pasarela de pagos", PAYMENTS_502, status="RESOLVED")
    register(service, "INC-H2", "Fallo de checkout", CHECKOUT_DOWN)
    register(service, "INC-H3", "Cuenta bloqueada", "Mi cuenta de usuario quedó bloqueada.")

    result = service.triage_incident("INC-5002", RETAIL_CART)

    assert set(result.similar_incident_ids) == {"INC-H1", "INC-H2"}  # incluye el RESUELTO
    assert len(result.similar_incident_ids) <= 3
    assert store.searches[-1] | {"query": None} == {
        "query": None, "limit": 3, "only_open": False, "exclude": "INC-5002", "min_similarity": 0.45,
    }
    assert result.component == "payments-gateway"
    assert result.duplicate_group_key == "payments-gateway:http-502"  # reutiliza la clave histórica
    assert "severidad P0" in llm.calls[0]  # el prompt incluyó la clasificación del historial


def test_historial_vacio_o_caido_no_aborta_la_clasificacion():
    llm = FakeStructuredLLM(understanding_llm)
    down, _ = agent_service(llm, InMemorySemanticStore(fail=True))

    result = down.triage_incident("INC-5003", CHECKOUT_DOWN)

    assert result.strategy == "langgraph_agent"
    assert result.similar_incident_ids == ()


# --- Escenario 3 -------------------------------------------------------------------------
@pytest.mark.parametrize(
    "llm",
    [
        FakeStructuredLLM(error=TimeoutError("Gemini timeout")),
        FakeStructuredLLM(error=RuntimeError("429 RESOURCE_EXHAUSTED")),
        FakeStructuredLLM(lambda p: {**understanding_llm(p), "severity": "P9"}),
        FakeStructuredLLM(lambda p: {**understanding_llm(p), "component": "billing"}),
        FakeStructuredLLM(lambda p: {**understanding_llm(p), "recommended_team": "Finance"}),
        FakeStructuredLLM(lambda p: {**understanding_llm(p), "duplicate_group_key": "Checkout Caído"}),
        FakeStructuredLLM(lambda p: {**understanding_llm(p), "duplicate_group_key": "auth-identity:x"}),
    ],
    ids=["timeout", "cuota", "severidad", "componente", "equipo", "clave-formato", "clave-prefijo"],
)
def test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida(llm):
    service, _ = agent_service(llm)

    result = service.triage_incident("INC-5004", PAYMENTS_502)

    assert result.strategy == "heuristic_fallback"
    assert (result.severity, result.duplicate_group_key) == ("P0", "payments-gateway:http-502")


def test_bdd_escenario_3_sin_gemini_api_key_degrada_al_motor_de_reglas():
    service, _ = agent_service(FakeStructuredLLM())
    service.triage_classifier.llm_factory = default_llm  # el real: sin clave lanza error

    result = service.triage_incident("INC-5005", PAYMENTS_502)
    via_factory = create_incident_service("sqlite:///:memory:").triage_incident("X", PAYMENTS_502)

    assert result.strategy == via_factory.strategy == "heuristic_fallback"
    assert via_factory.severity == "P0"


def test_respaldo_conserva_los_ids_recuperados_del_historial():
    service, _ = agent_service(FakeStructuredLLM(error=TimeoutError("timeout")))
    register(service, "INC-H1", "Caída de la pasarela de pagos", PAYMENTS_502)

    result = service.triage_incident("INC-5006", RETAIL_CART)

    assert result.strategy == "heuristic_fallback"
    assert result.similar_incident_ids == ("INC-H1",)


# --- Escenario 4 -------------------------------------------------------------------------
def test_bdd_escenario_4_entradas_vacias_se_rechazan_sin_invocar_agente(runner, monkeypatch):
    llm = FakeStructuredLLM(understanding_llm)
    service, store = agent_service(llm)
    client = TestClient(create_app(service))
    monkeypatch.setattr(cli_module, "create_incident_service", lambda: service)
    mcp_server.set_service(service)
    try:
        with pytest.raises(ValidationError):
            service.triage_incident("INC-1", "   ")
        assert client.post("/api/v1/incidents/triage", json={"incident_id": "", "raw_text": "x"}).status_code == 422
        assert client.post("/api/v1/incidents", json={"title": "t", "raw_text": "  "}).status_code == 422
        assert runner.invoke(cli_module.app, ["triage", "--incident-id", "X", "--raw-text", " "]).exit_code == 1
        with pytest.raises(ToolError, match="422"):
            mcp_server.triage_incident("INC-1", "")
    finally:
        mcp_server.set_service(None)

    assert llm.calls == [] and store.searches == []
    assert service.repository.list_active_incidents() == []


# --- Escenario 5 -------------------------------------------------------------------------
def test_bdd_escenario_5_paridad_rest_cli_y_mcp(runner, monkeypatch):
    service, _ = agent_service(FakeStructuredLLM(understanding_llm))
    register(service, "INC-H1", "Caída de la pasarela de pagos", PAYMENTS_502)
    client = TestClient(create_app(service))
    monkeypatch.setattr(cli_module, "create_incident_service", lambda: service)
    mcp_server.set_service(service)
    try:
        rest = client.post("/api/v1/incidents/triage", json={"incident_id": "INC-P", "raw_text": CHECKOUT_DOWN}).json()
        cli = json.loads(runner.invoke(cli_module.app, ["triage", "--incident-id", "INC-P", "--raw-text", CHECKOUT_DOWN]).stdout)
        mcp_triage = mcp_server.triage_incident("INC-P", CHECKOUT_DOWN)
        mcp_create = mcp_server.create_incident("Checkout caído", CHECKOUT_DOWN, incident_id="INC-P2")
    finally:
        mcp_server.set_service(None)

    assert rest == cli == mcp_triage
    assert rest["strategy"] == "langgraph_agent" and rest["similar_incident_ids"] == ["INC-H1"]
    assert mcp_create["triage_strategy"] == "langgraph_agent"
    assert mcp_create["similar_incident_ids"] == ["INC-H1"]
    assert (mcp_create["severity"], mcp_create["component"]) == (rest["severity"], rest["component"])


# --- Contrato y composición ---------------------------------------------------------------
def test_clasificadores_cumplen_el_puerto_y_servicio_sin_clasificador_conserva_heuristic():
    agent = LangGraphTriageAgent(None, RuleBasedTriageClassifier())
    assert isinstance(agent, TriageClassifierPort)
    assert isinstance(RuleBasedTriageClassifier(), TriageClassifierPort)
    bare = IncidentService(create_repository("sqlite:///:memory:"))
    assert bare.triage_incident("X", PAYMENTS_502).strategy == "heuristic"


def test_factory_inyecta_agente_solo_con_clave(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "clave-falsa")
    assert isinstance(create_incident_service("sqlite:///:memory:").triage_classifier, LangGraphTriageAgent)
    monkeypatch.setenv("GEMINI_API_KEY", "")
    classifier = create_incident_service("sqlite:///:memory:").triage_classifier
    assert isinstance(classifier, RuleBasedTriageClassifier) and classifier.strategy == "heuristic_fallback"

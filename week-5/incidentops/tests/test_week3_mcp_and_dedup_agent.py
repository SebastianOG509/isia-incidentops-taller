"""Semana 3 (Práctica Guiada): adaptador primario MCP y agente LangGraph de duplicados.

100 % offline: repositorio SQLite en memoria; sin Docker, sin red y sin Google AI.
"""

import asyncio
import re

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from src.adapters.inbound import mcp_server
from src.adapters.outbound.factory import create_incident_service, create_repository
from src.adapters.outbound.langgraph_duplicate_detector import (
    HeuristicDuplicateDetector,
    LangGraphDuplicateDetector,
    default_llm,
)
from src.application.services import IncidentService
from tests.fakes import FakeStructuredLLM, InMemorySemanticStore

PAYMENTS_502 = "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en cobros con tarjeta."
CHECKOUT_PARAPHRASE = (
    "Los clientes reportan que no pueden completar compras con tarjeta en la tienda web "
    "desde hace 10 minutos."
)


@pytest.fixture
def mcp_service():
    service = create_incident_service("sqlite:///:memory:")
    mcp_server.set_service(service)
    yield service
    mcp_server.set_service(None)


# --- Bloque 1: adaptador primario MCP -------------------------------------------------
def test_mcp_registra_las_herramientas_con_docstrings_detallados():
    tools = {tool.name: tool for tool in asyncio.run(mcp_server.mcp.list_tools())}

    assert {
        "triage_incident", "create_incident", "get_active_incidents_summary",
        "evaluate_incident_sla", "check_health",
    } <= set(tools)
    for tool in tools.values():
        description = tool.description or ""
        assert len(description.splitlines()) > 5, tool.name  # nunca de una sola línea
        assert "Returns" in description and "Errors" in description, tool.name


def test_mcp_tools_delegan_en_incident_service_con_la_misma_json_que_la_cli(mcp_service):
    triage = mcp_server.triage_incident("INC-1", PAYMENTS_502)
    created = mcp_server.create_incident(
        "Cuenta bloqueada", "mi cuenta aparece bloqueada", incident_id="INC-P2",
        created_at="2026-11-06T17:00:00",
    )
    sla = mcp_server.evaluate_incident_sla("INC-P2", "2026-11-09T09:00:00")
    summary = mcp_server.get_active_incidents_summary(reference_time="2026-11-09T09:00:00")

    assert triage["severity"] == "P1"  # 502 sin evidencia de caída total
    assert created["severity"] == "P2" and created["is_duplicate"] is False
    assert (sla["elapsed_minutes"], sla["remaining_minutes"]) == (120, 360)
    assert summary["total_active"] == 1
    assert mcp_server.check_health() == {"status": "ok", "database": "connected"}


def test_mcp_traduce_errores_de_aplicacion_a_tool_errors_controlados(mcp_service):
    with pytest.raises(ToolError, match="422"):
        mcp_server.triage_incident("INC-1", "   ")
    with pytest.raises(ToolError, match="404"):
        mcp_server.evaluate_incident_sla("INC-NOPE")
    with pytest.raises(ToolError, match="422"):
        mcp_server.create_incident("t", "x", created_at="ayer")
    mcp_server.create_incident("t", "x", incident_id="INC-DUP")
    with pytest.raises(ToolError, match="409"):
        mcp_server.create_incident("t", "x", incident_id="INC-DUP")


def test_mcp_call_tool_por_protocolo_devuelve_contenido_estructurado(mcp_service):
    result = asyncio.run(
        mcp_server.mcp.call_tool("check_health", {})
    )

    assert "connected" in str(result)


def test_heuristica_lexica_no_detecta_duplicado_parafraseado(mcp_service):
    """Demostración del Bloque 1.3: falso negativo de duplicate_group_key."""
    mcp_server.create_incident("Error 502 en pasarela de pagos", PAYMENTS_502, incident_id="INC-3101")
    paraphrase = mcp_server.create_incident(
        "Fallo al finalizar compra en checkout", CHECKOUT_PARAPHRASE, incident_id="INC-3102"
    )

    assert paraphrase["is_duplicate"] is False
    assert paraphrase["duplicate_of"] == []


# --- Bloque 2: agente LangGraph de duplicados (dobles offline) -------------------------
REDIS_TIMEOUT = ("Timeout en Redis de sesiones", "El cache Redis de sesiones responde con timeout en el checkout.")
REDIS_MEMORY = ("Redis de sesiones sin memoria", "El cache Redis de sesiones está lleno de memoria y rechaza tokens en el checkout.")


def _same_failure_responder(prompt: str) -> dict:
    """LLM falso: solo son duplicados los candidatos que hablan de pagos/cobros con tarjeta.

    Desde la Semana 5 los candidatos llegan delimitados como <untrusted_similar_incident id="...">.
    """
    blocks = re.findall(r'<untrusted_similar_incident id="(INC-[\w-]+)"[^>]*>(.*?)</untrusted_similar_incident>',
                        prompt, flags=re.S)
    duplicates = [cid for cid, body in blocks if "pago" in body.lower() and "redis" not in body.lower()]
    return {"duplicate_ids": duplicates, "rationale": "misma falla de cobro con tarjeta" if duplicates else "causas raíz distintas"}


def _agent_service(llm: FakeStructuredLLM, store: InMemorySemanticStore | None = None):
    repository = create_repository("sqlite:///:memory:")
    store = store or InMemorySemanticStore()
    detector = LangGraphDuplicateDetector(store, HeuristicDuplicateDetector(repository), llm_factory=llm.factory)
    return IncidentService(repository, semantic_store=store, duplicate_detector=detector), store, detector


def test_agente_detecta_duplicado_parafraseado_3101_vs_3102():
    llm = FakeStructuredLLM(_same_failure_responder)
    service, store, _ = _agent_service(llm)
    service.create_incident("Error 502 en pasarela de pagos", PAYMENTS_502, incident_id="INC-3101")

    paraphrase = service.create_incident(
        "Fallo al finalizar compra en checkout", CHECKOUT_PARAPHRASE, incident_id="INC-3102"
    )

    assert paraphrase.triage.duplicate_group_key != "payments-gateway:http-502"  # la heurística fallaría
    assert paraphrase.is_duplicate is True
    assert paraphrase.duplicate_of == ["INC-3101"]
    assert paraphrase.duplicate_strategy == "langgraph_semantic_verified"
    assert len(llm.calls) == 1
    assert set(store.rows) == {"INC-3101", "INC-3102"}  # ambos indexados tras guardar


def test_agente_rechaza_falso_positivo_semantico_de_redis():
    llm = FakeStructuredLLM(_same_failure_responder)
    service, store, detector = _agent_service(llm)
    service.create_incident(*REDIS_TIMEOUT, incident_id="INC-R1")

    memory = service.create_incident(*REDIS_MEMORY, incident_id="INC-R2")

    heuristic = HeuristicDuplicateDetector(service.repository).detect_open_duplicates(
        "INC-R3", *REDIS_MEMORY, memory.triage.duplicate_group_key
    )
    # Hasta la Semana 4 la heurística agrupaba por la clave genérica "reporting-api:unclassified" (falso positivo).
    # Desde la Semana 5 esa clave no prueba equivalencia y no se agrupa (cierra la ruta de supresión del RED de V2).
    assert memory.triage.duplicate_group_key.endswith(":unclassified")
    assert heuristic.duplicate_of == []
    assert memory.is_duplicate is False  # el verificador LLM los separa
    assert memory.duplicate_strategy == "langgraph_semantic_verified"
    assert len(llm.calls) == 1 and "INC-R1" in llm.calls[0]  # sí hubo candidato con alta similitud


def test_cortocircuito_sin_candidatos_no_llama_al_llm():
    llm = FakeStructuredLLM(_same_failure_responder)
    service, _, detector = _agent_service(llm)

    first = service.create_incident("Error 502 en pasarela de pagos", PAYMENTS_502, incident_id="INC-1")

    assert first.is_duplicate is False
    assert first.duplicate_strategy == "semantic_short_circuit"
    assert llm.calls == [] and detector.last_llm_calls == 0


def test_fallback_heuristico_si_falla_el_llm_o_el_store(monkeypatch):
    failing_llm = FakeStructuredLLM(error=TimeoutError("Gemini timeout"))
    service, _, _ = _agent_service(failing_llm)
    service.create_incident("Cobros", PAYMENTS_502, incident_id="INC-A")
    llm_down = service.create_incident("Cobros otra vez", PAYMENTS_502, incident_id="INC-B")
    assert llm_down.duplicate_strategy == "heuristic_fallback"
    assert llm_down.duplicate_of == ["INC-A"]  # misma clave → la heurística sí acierta

    store_down, _, _ = _agent_service(FakeStructuredLLM(_same_failure_responder), InMemorySemanticStore(fail=True))
    result = store_down.create_incident("Cobros", PAYMENTS_502, incident_id="INC-C")
    assert result.duplicate_strategy == "heuristic_fallback"

    monkeypatch.setenv("GEMINI_API_KEY", "")
    repository = create_repository("sqlite:///:memory:")
    store = InMemorySemanticStore()
    no_key = IncidentService(repository, store, LangGraphDuplicateDetector(store, HeuristicDuplicateDetector(repository), default_llm))
    no_key.create_incident("Cobros", PAYMENTS_502, incident_id="INC-D")
    assert no_key.create_incident("Cobros 2", PAYMENTS_502, incident_id="INC-E").duplicate_strategy == "heuristic_fallback"


def test_mcp_create_incident_y_search_similar_incidents_con_agente():
    service, _, _ = _agent_service(FakeStructuredLLM(_same_failure_responder))
    mcp_server.set_service(service)
    try:
        mcp_server.create_incident("Error 502 en pasarela de pagos", PAYMENTS_502, incident_id="INC-3201")
        dup = mcp_server.create_incident("Fallo al finalizar compra en checkout", CHECKOUT_PARAPHRASE, incident_id="INC-3202")
        mcp_server.create_incident(*REDIS_MEMORY, incident_id="INC-3203")
        found = mcp_server.search_similar_incidents("no pasan los pagos con tarjeta en checkout")
    finally:
        mcp_server.set_service(None)

    assert dup["is_duplicate"] is True and dup["duplicate_of"] == ["INC-3201"]
    assert dup["duplicate_strategy"] == "langgraph_semantic_verified"
    assert found["results"][0]["incident_id"] in {"INC-3201", "INC-3202"}
    assert {"incident_id", "title", "component", "status", "similarity_score", "snippet"} <= set(found["results"][0])


def test_search_similar_incidents_errores_controlados(mcp_service):
    with pytest.raises(ToolError, match="503"):  # SQLite: sin índice semántico
        mcp_server.search_similar_incidents("pagos")
    with pytest.raises(ToolError, match="422"):
        mcp_server.search_similar_incidents("   ")
    with pytest.raises(ToolError, match="422"):
        mcp_server.search_similar_incidents("pagos", limit=0)


def test_factory_sin_clave_o_con_sqlite_usa_detector_heuristico(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "clave-falsa")
    sqlite_service = create_incident_service("sqlite:///:memory:")
    assert isinstance(sqlite_service.duplicate_detector, HeuristicDuplicateDetector)
    assert sqlite_service.semantic_store is None

    pg_service = create_incident_service("postgresql://u:p@127.0.0.1:1/x")
    assert isinstance(pg_service.duplicate_detector, LangGraphDuplicateDetector)

    monkeypatch.setenv("GEMINI_API_KEY", "")
    no_key = create_incident_service("postgresql://u:p@127.0.0.1:1/x")
    assert isinstance(no_key.duplicate_detector, HeuristicDuplicateDetector)

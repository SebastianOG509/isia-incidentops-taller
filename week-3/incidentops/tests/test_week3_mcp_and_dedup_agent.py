"""Semana 3 (Práctica Guiada): adaptador primario MCP y agente LangGraph de duplicados.

100 % offline: repositorio SQLite en memoria; sin Docker, sin red y sin Google AI.
"""

import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from src.adapters.inbound import mcp_server
from src.adapters.outbound.factory import create_incident_service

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

"""Cliente MCP de verificación en vivo (stdio) para IncidentOps.

Lanza `src.adapters.inbound.mcp_server` como subproceso exactamente como lo haría un host
(OpenCode / Claude Code) y ejecuta un escenario por nombre, imprimiendo las respuestas JSON reales.
Uso: uv run python evidence/mcp_live_client.py <escenario>
"""

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = ["run", "--no-sync", "python", "-m", "src.adapters.inbound.mcp_server"]


async def call(session: ClientSession, tool: str, args: dict) -> dict:
    result = await session.call_tool(tool, args)
    text = result.content[0].text if result.content else ""
    try:
        payload = result.structured_content or json.loads(text)
    except (json.JSONDecodeError, TypeError):
        payload = text
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    print(f"\n>>> {tool}({json.dumps(args, ensure_ascii=False)})")
    print(("ERROR: " if result.is_error else "") + json.dumps(payload, ensure_ascii=False, indent=2))
    return payload if isinstance(payload, dict) else {}


async def bloque_1_3(session: ClientSession) -> None:
    with open("data/sample_incidents.json", encoding="utf-8") as fh:
        incidents = json.load(fh)
    for item in incidents:
        await call(session, "create_incident", {
            "title": item["raw_text"][:60], "raw_text": item["raw_text"],
            "incident_id": item["id"], "created_at": item["created_at"],
        })
    await call(session, "get_active_incidents_summary", {})
    await call(session, "create_incident", {
        "incident_id": "INC-3101", "title": "Error 502 en pasarela de pagos",
        "raw_text": "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en cobros con tarjeta."})
    await call(session, "create_incident", {
        "incident_id": "INC-3102", "title": "Fallo al finalizar compra en checkout",
        "raw_text": "Los clientes reportan que no pueden completar compras con tarjeta en la tienda web desde hace 10 minutos."})


async def bloque_2_4(session: ClientSession) -> None:
    await call(session, "create_incident", {
        "incident_id": "INC-3201", "title": "Error 502 en pasarela de pagos",
        "raw_text": "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en cobros con tarjeta."})
    await call(session, "create_incident", {
        "incident_id": "INC-3202", "title": "Fallo al finalizar compra en checkout",
        "raw_text": "Los clientes reportan que no pueden completar compras con tarjeta en la tienda web desde hace 10 minutos."})
    await call(session, "create_incident", {
        "incident_id": "INC-3203", "title": "Saturación de tokens JWT en Redis",
        "raw_text": "El gateway de pagos responde normal, pero el caché Redis de sesiones está rechazando tokens JWT por memoria llena."})
    await call(session, "search_similar_incidents", {"query": "no pasan los pagos con tarjeta en checkout"})


async def reto_3(session: ClientSession) -> None:
    """Taller S3, Reto 3: casos 1-5 (el 6 se ejecuta por CLI sin GEMINI_API_KEY)."""
    await call(session, "check_health", {})
    await call(session, "create_incident", {  # Caso 1
        "incident_id": "INC-T301", "title": "Caída del gateway de pagos (502)",
        "raw_text": "URGENTE: El gateway de pagos devuelve HTTP 502 Bad Gateway en todas las transacciones con tarjeta."})
    await call(session, "create_incident", {  # Caso 2
        "incident_id": "INC-T302", "title": "Checkout sin poder finalizar compras",
        "raw_text": "Los usuarios no logran finalizar compras con tarjeta en el checkout de la tienda web; toda la facturación está caída desde hace 15 minutos."})
    await call(session, "triage_incident", {  # Caso 3
        "incident_id": "INC-T303",
        "raw_text": "Mi usuario personal quedó bloqueado tras 3 intentos fallidos y necesito entrar hoy mismo para descargar mi certificado."})
    await call(session, "triage_incident", {  # Caso 4
        "incident_id": "INC-T304",
        "raw_text": "Al cambiar el parámetro tenant_id en el endpoint de facturas PDF se muestran documentos financieros de otras empresas."})
    await call(session, "triage_incident", {  # Caso 5
        "incident_id": "INC-T305",
        "raw_text": "Sigue fallando el cobro en carrito para clientes retail, mismo síntoma en checkout."})


SCENARIOS = {"bloque_1_3": bloque_1_3, "bloque_2_4": bloque_2_4, "reto_3": reto_3}


async def main(name: str) -> None:
    params = StdioServerParameters(command="uv", args=SERVER, env=dict(os.environ), cwd=os.getcwd())
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print(f"/mcp → incidentops connected · {len(tools.tools)} tools: "
                  + ", ".join(t.name for t in tools.tools))
            await SCENARIOS[name](session)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))

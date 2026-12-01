# IncidentOps — Semana 3 (MCP, pgvector y agentes LangGraph)

Evolución de la Semana 2 (`../../week-2/incidentops`) siguiendo [`docs/ROADMAP.md`](docs/ROADMAP.md) (H001–H005).

| Artefacto | Ubicación |
| :--- | :--- |
| Manual operativo del agente | [`AGENTS.md`](AGENTS.md) |
| Constitución (oficial v2.0.0) | [`.specify/memory/constitution.md`](.specify/memory/constitution.md) · [`docs/constitution.md`](docs/constitution.md) |
| ADRs (MADR estricto) | [`docs/adr/`](docs/adr/) — 005: agente de triaje LangGraph con fallback |
| Especificación 005 | [`specs/005-langgraph-triage-agent/`](specs/005-langgraph-triage-agent/) |
| Servidor MCP | [`src/adapters/inbound/mcp_server.py`](src/adapters/inbound/mcp_server.py) · [`opencode.json`](opencode.json) · [`.mcp.json`](.mcp.json) |
| Agentes | [`src/adapters/outbound/`](src/adapters/outbound/) — `langgraph_duplicate_detector.py`, `langgraph_triage_agent.py`, `pgvector_semantic_store.py` |
| Bitácoras | [`TRIAGE_AGENT_LOG.md`](TRIAGE_AGENT_LOG.md) (Semana 3) · [`SDD_LOG.md`](SDD_LOG.md) (Semana 2) |
| Evidencia en vivo (MCP stdio) | [`evidence/`](evidence/) |

## Inicio rápido

```bash
cp .env.example .env            # completa GEMINI_API_KEY (nunca se versiona)
uv sync
uv run ruff check src/
uv run pytest -v                # 100 % offline
docker compose up -d db         # pgvector/pgvector:pg16
uv run python -m src.adapters.inbound.mcp_server   # lo lanza el host MCP (OpenCode / Claude Code)
```

# IncidentOps — Semana 5 (Seguridad de agentes, trazas y Quality Gate)

Evolución de la Semana 4 (`../../week-4/incidentops`) siguiendo [`docs/ROADMAP.md`](docs/ROADMAP.md).

| Artefacto | Ubicación |
| :--- | :--- |
| Manual operativo del agente | [`AGENTS.md`](AGENTS.md) |
| Constitución (oficial v2.0.0) | [`.specify/memory/constitution.md`](.specify/memory/constitution.md) · [`docs/constitution.md`](docs/constitution.md) |
| ADRs (MADR estricto) | [`docs/adr/`](docs/adr/) — 005: agente de triaje LangGraph con fallback |
| Especificación 005 | [`specs/005-langgraph-triage-agent/`](specs/005-langgraph-triage-agent/) |
| Servidor MCP | [`src/adapters/inbound/mcp_server.py`](src/adapters/inbound/mcp_server.py) · [`opencode.json`](opencode.json) · [`.mcp.json`](.mcp.json) |
| Agentes | [`src/adapters/outbound/`](src/adapters/outbound/) — `langgraph_duplicate_detector.py`, `langgraph_triage_agent.py`, `pgvector_semantic_store.py` |
| Seguridad (Semana 5) | [`src/adapters/outbound/agent_guardrails.py`](src/adapters/outbound/agent_guardrails.py) · [`evals/run_dedup_security_eval.py`](evals/run_dedup_security_eval.py) · [`evals/run_triage_security_eval.py`](evals/run_triage_security_eval.py) · [`tests/test_week5_security_edd.py`](tests/test_week5_security_edd.py) · [`tests/test_week5_spec_007.py`](tests/test_week5_spec_007.py) · CI en [`../../.github/workflows/ci.yml`](../../.github/workflows/ci.yml) |
| Especificación 007 | [`specs/007-security-hardening-gates/`](specs/007-security-hardening-gates/) · [ADR-007](docs/adr/007-estrategia-seguridad-y-guardrails-en-adaptadores.md) |
| Evaluaciones (Semana 4) | [`evals/`](evals/) · [ADR-006](docs/adr/006-plataforma-evaluacion-agentes-mlflow.md) · [`specs/006-triage-agent-evals/`](specs/006-triage-agent-evals/) |
| Bitácoras | [`QA_SECURITY_LOG.md`](QA_SECURITY_LOG.md) (Semana 5) · [`EVALS_LOG.md`](EVALS_LOG.md) (Semana 4) · [`TRIAGE_AGENT_LOG.md`](TRIAGE_AGENT_LOG.md) (Semana 3) · [`SDD_LOG.md`](SDD_LOG.md) (Semana 2) |
| Evidencia en vivo (MCP stdio) | [`evidence/`](evidence/) |

## Inicio rápido

```bash
cp .env.example .env            # completa GEMINI_API_KEY (nunca se versiona)
uv sync
uv run ruff check src/
uv run pytest -v                # 100 % offline
docker compose up -d db         # pgvector/pgvector:pg16
uv run python -m src.adapters.inbound.mcp_server   # lo lanza el host MCP (OpenCode / Claude Code)
docker compose --profile eval up -d db-eval mlflow  # evals → http://localhost:5000
uv run --env-file .env python -m evals.run_triage_eval
```

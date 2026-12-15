# AGENTS.md — IncidentOps

Manual operativo del repositorio para agentes de código. Describe **cómo operar** el proyecto hoy;
las reglas innegociables viven en `docs/constitution.md` y las decisiones en `docs/adr/`.

## Estructura actual (Arquitectura Hexagonal, ADR-003)

```
data/sample_incidents.json        10 reportes de referencia (INC-1001..INC-1010)
docs/ROADMAP.md                   Hitos de producto H001–H004
docs/constitution.md              Constitución del proyecto
docs/adr/                         ADRs (000-template MADR estricto, 001-006)
specs/                            Especificaciones BDD (001 manual; 002+ generadas con Spec Kit)
.specify/memory/constitution.md   Constitución oficial de Spec Kit (manda sobre docs/constitution.md)
.opencode/commands/               Comandos /speckit.*
.opencode/skills/                 Skills: hexagonal-architecture, bdd-acceptance, adr-writer,
                                  security-auditor, qa-test-auditor
src/domain/                       Núcleo puro: models.py, triage_rules.py, sla_calculator.py
src/application/                  ports.py (IncidentRepositoryPort) y services.py (IncidentService)
src/adapters/inbound/             api/ (FastAPI), cli.py (Typer), mcp_server.py (MCP stdio), presenters.py
src/adapters/outbound/            sqlite/postgres repositories, pgvector_semantic_store.py,
                                  langgraph_duplicate_detector.py, langgraph_triage_agent.py,
                                  factory.py (create_incident_service: única raíz de composición),
                                  agent_guardrails.py (saneo + XML untrusted + guardias), observability.py (trazas opt-in)
Dockerfile, .dockerignore, docker-compose.yml   Runtime (api + db pgvector/pgvector:pg16)
opencode.json, .mcp.json          Registro del servidor MCP incidentops (OpenCode / Claude Code)
.env.example                      Plantilla de variables (copiar a .env; .env nunca se versiona)
tests/                            Pruebas de aceptación BDD (test_spec_<NNN>_*.py, test_week*_*.py)
evals/                            Evaluaciones MLflow 3 (ADR-006): seed_corpus, datasets/, scorers/,
                                  run_dedup_eval, run_triage_eval, inspect_eval (fuera del núcleo)
```

## Comandos

Ejecutar siempre desde `week-5/incidentops/` con `uv`:

```bash
uv sync
uv run ruff check src/ evals/ tests/              # fronteras hexagonales (TID251/TID252; mlflow solo en evals/)
uv run pytest -v                                  # pruebas de aceptación BDD
uv run pytest --cov=src/domain --cov=src/application --cov-fail-under=80   # quality gate de cobertura
uv run python -m src.domain.triage_rules          # auditoría 10/10 del triaje
uv run python -m src.domain.sla_calculator        # verificación determinista ADR-002
uv run python -m src.adapters.inbound.cli triage --incident-id INC-1001 --raw-text "..."
uv run python -m src.adapters.inbound.cli summary [--component X] [--reference-time ISO]
uv run python -m src.adapters.inbound.cli create --title "..." --raw-text "..." [--incident-id] [--created-at] [--status]
uv run python -m src.adapters.inbound.cli sla INC-XXXXXXXX [--reference-time ISO]
uv run python -m src.adapters.inbound.cli health                 # SELECT 1 real (exit 0/1)
uv run uvicorn src.adapters.inbound.api.app:app --reload   # API en http://localhost:8000/docs
uv run python -m src.adapters.inbound.mcp_server          # servidor MCP (stdio; lo lanza el host)
set -a; source .env; set +a                               # cargar DATABASE_URL y GEMINI_*
docker compose config -q && echo "Compose OK"
docker compose --profile eval up -d db-eval mlflow       # evals: db-eval + MLflow UI en http://localhost:5000
uv run --env-file .env python -m evals.seed_corpus       # siembra aislada (nunca la base operativa)
uv run --env-file .env python -m evals.run_dedup_eval [--skip-judge]
uv run --env-file .env python -m evals.run_triage_eval [--skip-judge]
uv run --env-file .env python -m evals.run_dedup_security_eval --run-name dedup_hardened_after
uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals [--output evals/x_report.md]
docker compose up --build                                 # api + db; http://localhost:8000/health
```

## Reglas de trabajo del agente

1. Alternar **Plan → Build**: analizar y proponer primero; editar solo tras aprobación humana.
2. Respetar `docs/constitution.md`; no añadir dependencias sin spec/plan/ADR que lo justifique.
3. Los adaptadores primarios solo delegan en `IncidentService`; nada de reglas de negocio fuera de `src/domain/`.
4. Toda decisión arquitectónica estructural se registra antes en `docs/adr/` usando `000-template.md`.
5. Una tarea está terminada solo cuando `uv run ruff check src/` y `uv run pytest -v` pasan al 100 %.
6. Flujo de cada hito: `/speckit.specify → clarify → plan → tasks → analyze → implement`.

Variables de entorno: `DATABASE_URL` (`postgresql://...` → PostgreSQL; por defecto `sqlite:///:memory:`; usa `sqlite:///incidentops.db`
para que la CLI conserve datos entre invocaciones). Las horas con zona se normalizan a hora local UTC-05:00.
`TEST_POSTGRES_URL` (opcional) activa la prueba de contrato contra un PostgreSQL real.
`GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL`: con PostgreSQL + clave se activan pgvector y el agente
LangGraph de duplicados; sin clave o con SQLite se usa la heurística. `DB_HOST_PORT` cambia el puerto publicado de `db`.
Regla MCP: el servidor usa stdio; nunca escribir en stdout (logs a `sys.stderr`).
Triaje (ADR-005): con `GEMINI_API_KEY` clasifica `LangGraphTriageAgent` (`strategy="langgraph_agent"`) y degrada al
motor de reglas (`"heuristic_fallback"`); sin clave siempre `"heuristic_fallback"`. Las pruebas borran `GEMINI_API_KEY`
(fixture autouse) y nunca llaman a la red.
Evals (ADR-006): `EVAL_DATABASE_URL` debe apuntar a una base `*_eval` distinta de `DATABASE_URL` (lo verifica
`resolve_eval_database_url`); `GEMINI_JUDGE_MODEL` (por defecto `gemini-3.8-flash`) distinto del modelo del agente;
`EVAL_DB_HOST_PORT` cambia el puerto publicado de `db-eval`. Los runners limitan el paralelismo de MLflow para la cuota
gratuita (`configure_free_tier_throttling`). Si un runner parece colgado, revisa `docker logs incidentops-mlflow`
("Child process died") y reinicia el contenedor `mlflow`.
Seguridad (Semana 5): todo contenido externo que llega a un LLM se sanea y se envuelve en `<untrusted_...>`
(`agent_guardrails.py`); las decisiones del agente pasan por guardias deterministas. `MLFLOW_TRACING_ENABLED=true`
activa trazas con atributos `guardrail.*` (apagado por defecto). `INCIDENTOPS_MCP_READONLY=true` deshabilita
`create_incident` en MCP. El triaje aplica `enforce_triage_security_floor` solo si detecta inyección (Spec 007).
API: `INCIDENTOPS_API_KEY` con valor exige `X-API-Key` en `/api/v1/incidents*` (`/health` público); límites
`incident_id` 64 / `title` 200 / `raw_text` 4000 en el caso de uso (REST/CLI/MCP). SQL siempre estático y parametrizado;
nada de `assert` en `src/` (usa `raise`). El CI (`.github/workflows/ci.yml` en la raíz del repo) ejecuta ruff,
`ruff check --select S src/`, pytest con cobertura ≥ 80 % y `docker compose --profile eval config`.

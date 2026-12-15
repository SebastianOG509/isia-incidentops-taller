<!--
Sync Impact Report
- Version change: 2.1.0 → 2.2.0 (MINOR: principio nuevo VIII por ADR-007)
- Principios añadidos: VIII. Seguridad de Agentes y Fronteras (defensa en profundidad en adaptadores)
- Secciones modificadas: Restricciones Tecnológicas (+ ruff S, contenedor no-root), Flujo de Desarrollo (+ quality gate CI)
- Secciones eliminadas: ninguna
- Fuentes: docs/adr/007-estrategia-seguridad-y-guardrails-en-adaptadores.md
- TODOs diferidos: ninguno
-->
# IncidentOps Constitution

## Core Principles

### I. Núcleo de Dominio Puro y Determinista

Las reglas de negocio deterministas viven **una sola vez** en `src/domain/` (`models.py`,
`triage_rules.py`, `sla_calculator.py`), MUST producir el mismo resultado para la misma entrada y MUST
permanecer libres de SDKs de LLM, LangGraph, MCP o cualquier dependencia de red.

- SLA (ADR-002): P0 = 60 min y P1 = 240 min en reloj 24/7; P2 = 480 min y P3 = 1440 min solo en
  horario hábil (L-V 08:00–18:00). Incumplido = transcurrido estrictamente mayor al permitido.
- Escalamiento preventivo al 75 % del SLA para incidentes abiertos, aun si ya incumplieron.
- Severidades válidas: `P0`–`P3`. Equipos válidos: `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`.
- Estados: `OPEN`, `IN_PROGRESS`, `ESCALATION_REQUIRED` (abiertos) y `RESOLVED`.
- `classify_incident_report` es la **línea base y el respaldo determinista** del triaje (ADR-005): ya
  no es el único clasificador, pero MUST seguir existiendo, sin dependencias externas, y ser el
  resultado garantizado cuando un clasificador con IA no pueda responder.
- La clave de correlación (`componente:síntoma`) la produce el clasificador de triaje vigente.

*Razón*: duplicar reglas en API, CLI o SQL genera divergencias silenciosas; y un triaje que dependa de
la red dejaría de responder justo en un incidente mayor.

### II. Arquitectura Hexagonal Estricta (ADR-003)

- `src/domain/` MUST importar solo la biblioteca estándar; ningún framework, HTTP, driver de BD,
  ORM ni otra capa del proyecto.
- `src/application/` contiene `ports.py` (puertos secundarios como `typing.Protocol`) y
  `services.py` (`IncidentService`); MUST importar solo biblioteca estándar y `src.domain`.
- `src/adapters/inbound/` (FastAPI, Typer y futuros como MCP) MUST delegar en `IncidentService` y
  MUST NOT importar drivers de BD ni repositorios concretos; obtiene el repositorio mediante
  `src.adapters.outbound.factory`.
- `src/adapters/outbound/` implementa los puertos y es intercambiable vía `DATABASE_URL`.
- Las fronteras se verifican estáticamente con Ruff (`uv run ruff check src/`, reglas `TID251`
  banned-api y `TID252` ban-relative-imports en `ruff.toml` jerárquicos por capa).

*Razón*: las fronteras que no se verifican automáticamente se degradan.

### III. Paridad de Adaptadores Primarios

Toda capacidad expuesta por REST MUST existir también en la CLI (y viceversa), invocando el mismo
método de `IncidentService`, con la misma validación y semántica de error
(`422` en REST ⇔ código de salida `1` en CLI; `404` ⇔ código `1`).

### IV. Persistencia Dual SQLite/PostgreSQL sin ORM (ADR-004)

La persistencia usa SQL explícito y parametrizado, **sin ORMs**. Hay dos adaptadores secundarios que
MUST cumplir el mismo `IncidentRepositoryPort` (incluido `check_health()`):
- **SQLite** (`sqlite3` estándar): desarrollo local y pruebas; `sqlite:///:memory:` por defecto.
- **PostgreSQL** (`psycopg[binary]`, `dict_row`, parámetros `%s`, `INSERT ... ON CONFLICT DO UPDATE`):
  producción en contenedores.

El adaptador se elige **solo** en `src.adapters.outbound.factory.create_repository(DATABASE_URL)`:
`postgresql://...` → PostgreSQL; `sqlite:///...` o variable ausente → SQLite. Las marcas de tiempo se
guardan como texto ISO 8601 en hora local de operación en ambos motores (paridad temporal). Añadir otro
motor MUST estar precedido por un ADR aceptado y una enmienda de esta Constitución.

### V. Especificación BDD y Verificación Determinista (NON-NEGOTIABLE)

Toda funcionalidad nace de un `spec.md` con escenarios `Given / When / Then` en lenguaje de
negocio (sin nombres de clases ni tablas). Cada escenario MUST tener al menos una prueba de
aceptación `test_bdd_*` que use `TestClient` y/o `CliRunner` sobre almacenamiento aislado.
Ninguna tarea se considera terminada si `uv run ruff check src/` o `uv run pytest -v` fallan.

### VI. Clasificadores con IA tras Puertos, con Respaldo Determinista (ADR-005)

- Todo clasificador o agente con IA MUST residir en `src/adapters/outbound/` e implementar un puerto de
  `src/application/ports.py` (`TriageClassifierPort`, `DuplicateDetectorPort`). Ningún adaptador
  primario elige ni importa el agente: la composición vive solo en `src.adapters.outbound.factory`.
- MUST degradar automáticamente al motor determinista ante falta de `GEMINI_API_KEY`, error, tiempo
  agotado o salida fuera de los literales válidos del dominio, y MUST declarar la estrategia usada
  (`strategy`) en su resultado.
- El contexto del agente proviene del historial de incidentes vía `IncidentSemanticSearchPort`; no se
  incorporan *playbooks* ni *runbooks* externos.
- Sus pruebas MUST ser 100 % offline, con dobles deterministas del LLM y del índice semántico.

### VII. Evaluación Sistemática y Aislada de Agentes (ADR-006)

- Todo código de evaluación MUST residir en `evals/` (datasets, scorers, runners), fuera del núcleo.
  `mlflow` MUST estar prohibido por Ruff (`TID251`) en `src/domain/`, `src/application/` y
  `src/adapters/inbound/`; `evals/` puede consumir `src/`, nunca al revés.
- Las evaluaciones MUST ejecutarse contra contenedores dedicados (`profiles: ["eval"]`: `db-eval` y
  `mlflow`), con una base `*_eval` que se vacía y se siembra en cada corrida. Ninguna evaluación MAY leer
  ni escribir la base operativa (guarda explícita en código: `resolve_eval_database_url`).
- Toda evaluación de un agente MUST combinar scorers deterministas sobre su contrato estructurado
  (decisión, literales del dominio, estrategia) con un *LLM-as-a-Judge* sobre la justificación, cuyo
  modelo (`GEMINI_JUDGE_MODEL`) MUST ser distinto del modelo del agente y razonar antes de decidir.
- Cada suite MUST tener pruebas unitarias 100 % offline en `tests/` (sin Gemini, Docker ni servidor
  MLflow) y el juez MUST auditarse periódicamente contra veredictos humanos (matriz de confusión y
  acuerdo ajustado al azar).

### VIII. Seguridad de Agentes y Fronteras (ADR-007)

- **Pureza del dominio**: `src/domain/` MUST NOT contener lógica de prompts, guardrails ni detección de
  inyección. Los guardrails viven en `src/adapters/outbound/agent_guardrails.py`, junto a los agentes.
- **Contenido no confiable delimitado**: todo texto externo (reportes, títulos, incidentes recuperados del
  índice semántico) que llegue a un LLM MUST sanearse y envolverse en etiquetas `<untrusted_...>` que el
  prompt de sistema declare como datos; toda respuesta MCP con textos de usuarios MUST incluir
  `untrusted_content_warning`.
- **Guardias deterministas**: la decisión de un agente (y de su ruta de respaldo) MUST pasar por una
  guardia determinista que impida que una directiva maliciosa la altere; las instrucciones al modelo no son
  la única barrera.
- **Mínimo privilegio por defecto**: la escritura MCP MUST poder deshabilitarse (`INCIDENTOPS_MCP_READONLY`),
  la API MUST soportar autenticación opcional por `X-API-Key`, límites de tamaño de entrada y errores sin
  detalles internos, y el contenedor MUST ejecutarse sin privilegios de root.
- **Compuertas de calidad y seguridad en CI**: cada cambio MUST pasar `ruff check`, `ruff check --select S`
  sobre `src/`, pytest con cobertura ≥ 80 % de `src/domain` y `src/application`, y validación de Compose.
  Cada control de seguridad MUST tener pruebas negativas offline y un eval adversarial con controles
  benignos que mida el bloqueo excesivo.

## Restricciones Tecnológicas

- Python `>=3.10` gestionado exclusivamente con `uv` (`uv add`, `uv run`, `uv.lock` versionado).
- REST: FastAPI + Pydantic v2. CLI: Typer. Pruebas: pytest + httpx. Análisis estático: Ruff.
- Driver PostgreSQL: `psycopg[binary]` (ADR-004); su import solo se permite en `src/adapters/outbound/`.
- IA y protocolos (ADR-005): `langgraph`, `langchain-google-genai` y `pgvector` solo en
  `src/adapters/outbound/`; `mcp` solo en `src/adapters/inbound/mcp_server.py`. Ruff (`TID251`) lo
  bloquea en `src/domain/` y `src/application/`.
- Evaluación (ADR-006): `mlflow` solo en `evals/`; servicios `db-eval` (pgvector) y `mlflow`
  (`ghcr.io/mlflow/mlflow:v3.18.0`) bajo el perfil `eval` de Docker Compose.
- Seguridad (ADR-007): análisis estático con Ruff `S` (flake8-bandit) limpio en `src/`; SQL siempre estático y
  parametrizado; imagen Docker con usuario sin privilegios; trazas opt-in (`MLFLOW_TRACING_ENABLED`).
- Runtime de producción: Docker Compose con servicios `api` (`python:3.12-slim` + `uv`) y `db`
  (`postgres:16-alpine`, volumen persistente); la suite de pruebas MUST seguir ejecutándose sin Docker.
- Toda dependencia nueva MUST estar justificada por un spec, plan o ADR aprobado.

## Flujo de Desarrollo

1. Decisión estructural nueva → ADR (`docs/adr/000-template.md`) → enmienda de esta Constitución.
2. Hito → `/speckit.specify` → `/speckit.clarify` → `/speckit.plan` → `/speckit.tasks` →
   `/speckit.analyze` → `/speckit.implement`.
3. Curaduría humana de `spec.md`, `plan.md` y `tasks.md` antes de implementar (concisión, sin
   requisitos inventados fuera de esta Constitución).
4. Todo cambio en un agente (prompt, modelo, umbral) se compara contra su línea base con la suite de
   `evals/` antes de aceptarse.
5. Todo push y pull request a `main` pasa el *quality gate* de `.github/workflows/ci.yml`.

## Governance

Esta Constitución prevalece sobre cualquier otra práctica del repositorio. Las enmiendas requieren
un ADR que las justifique, actualización de versión semántica (MAJOR: eliminación o redefinición
de principios; MINOR: principio o sección nuevos o ampliados; PATCH: redacción) y revisión de
`plan.md` vigentes. Cada `/speckit.plan` y `/speckit.analyze` MUST verificar el cumplimiento de
estos principios. La guía operativa del agente está en `AGENTS.md`.

**Version**: 2.2.0 | **Ratified**: 2026-11-24 | **Last Amended**: 2026-12-15

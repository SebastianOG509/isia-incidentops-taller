# Implementation Plan: Triaje Agéntico con Respaldo Determinista

**Branch**: `005-langgraph-triage-agent` | **Date**: 2026-12-01 | **Spec**: [spec.md](spec.md)

**Input**: `specs/005-langgraph-triage-agent/spec.md` · Decisión: ADR-005 · Constitución v2.0.0

## Summary

Introducir `TriageClassifierPort` y un `LangGraphTriageAgent` (outbound) que recupera incidentes similares
(`IncidentSemanticSearchPort`), razona con Gemini (salida estructurada) y valida su salida contra los literales
del dominio, degradando a `RuleBasedTriageClassifier` (motor de reglas del dominio). `IncidentService` usa el
puerto en `triage_incident` y `create_incident`; REST, CLI y MCP exponen `strategy` y `similar_incident_ids`.

## Technical Context

**Language/Version**: Python >=3.10 (uv) · **Dependencias**: ya instaladas (`langgraph`, `langchain-google-genai`)
**Storage**: sin cambios de esquema (la clasificación ya se persiste en `incidents`)
**Testing**: pytest 100 % offline: `InMemorySemanticStore` + `FakeStructuredLLM` (`tests/fakes.py`); fixture
autouse que elimina `GEMINI_API_KEY` del entorno de pruebas para que ninguna prueba llame a la red
**Constraints**: timeout LLM 20 s, `max_retries=1`; dominio y aplicación sin SDKs (Ruff TID251)

## Constitution Check

| Principio | Cumplimiento |
| :--- | :--- |
| I. Dominio puro | `classify_incident_report` intacto; solo se añaden 2 campos con default a `TriageResult` y constantes de literales. ✅ |
| II. Hexagonal | Puerto en `application/ports.py`; agente y adaptador de reglas en `adapters/outbound/`; inbound no los importa (TID251). ✅ |
| III. Paridad | `presenters.py` serializa igual para REST, CLI y MCP. ✅ |
| VI. IA tras puertos | Respaldo obligatorio y `strategy` declarada; pruebas offline. ✅ |
| V. BDD | 5 escenarios ↔ `tests/test_spec_005_triage_agent.py`. ✅ |

## Decisiones técnicas (research condensado)

- **Grafo**: `START → retrieve_similar_incidents → reason_triage →(route_after_reasoning)→ END | fallback_rule_based → END`.
  La recuperación nunca aborta (error → lista vacía). `reason_triage` captura cualquier excepción (sin clave,
  timeout, cuota) y valida la salida; si algo falla deja `error` en el estado y el enrutador va al respaldo.
- **Salida estructurada con `str`, validada después** (no `Literal` en el esquema): así una severidad/componente
  inválido no explota dentro del SDK sino que se detecta y se enruta al respaldo de forma explícita y testeable.
- **Contexto del historial**: para cada similar recuperado, el agente consulta su clasificación persistida
  (`IncidentRepositoryPort.get_incident`: severidad, equipo, clave) para poder reutilizar la clave (decisión Q1).
  *Alternativa rechazada*: añadir columnas de clasificación a `incident_embeddings` (duplica datos del repositorio).
- **Composición** (`create_incident_service`): con `GEMINI_API_KEY` → `LangGraphTriageAgent(store|None, repo,
  RuleBasedTriageClassifier("heuristic_fallback"))`; sin clave → `RuleBasedTriageClassifier("heuristic_fallback")`.
  `IncidentService` sin clasificador inyectado conserva `strategy="heuristic"` (compatibilidad S1/S2).
- **Validación de entradas** sigue en el servicio antes de clasificar (ningún adaptador llama al agente con vacíos).

## Modelo y contratos

- `TriageResult` + `strategy: str = "heuristic"`, `similar_incident_ids: tuple[str, ...] = ()`.
- `TriageClassifierPort.classify(incident_id: str, raw_text: str) -> TriageResult`.
- REST `TriageResponse` + `strategy`, `similar_incident_ids`; `IncidentCreatedResponse` + `triage_strategy`,
  `similar_incident_ids`. CLI y MCP: mismos campos; docstrings MCP de `triage_incident` y `create_incident` ampliados.

## Project Structure

```text
src/domain/models.py                         # TriageResult extendido + SEVERITIES, TEAMS
src/domain/triage_rules.py                   # COMPONENTS (desde ComponentName)
src/application/{ports,services}.py          # TriageClassifierPort, inyección y uso
src/adapters/outbound/langgraph_triage_agent.py  # NUEVO: RuleBasedTriageClassifier, LangGraphTriageAgent
src/adapters/outbound/factory.py             # composición del clasificador
src/adapters/inbound/{presenters,cli,mcp_server}.py, api/schemas.py
tests/conftest.py, tests/test_spec_005_triage_agent.py
```

**Structure Decision**: mismas capas; research, data-model y contracts condensados aquí.

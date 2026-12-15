# Tasks: Triaje Agéntico con Respaldo Determinista

**Input**: `specs/005-langgraph-triage-agent/` (spec.md, plan.md) · ADR-005
**Tests**: obligatorios y 100 % offline. Formato: `- [ ] T### [P] [US#] descripción + ruta`.

## Phase 1: Foundational

- [x] T001 [P] `TriageResult` + `strategy`/`similar_incident_ids`; constantes `SEVERITIES`, `TEAMS` en src/domain/models.py y `COMPONENTS` en src/domain/triage_rules.py
- [x] T002 `TriageClassifierPort` en src/application/ports.py
- [x] T003 `IncidentService(..., triage_classifier=None)` usado por `triage_incident` y `create_incident` en src/application/services.py
- [x] T004 Fixture autouse sin `GEMINI_API_KEY` en tests/conftest.py

## Phase 2: US1 + US3 — Agente y respaldo (P1) 🎯 MVP

- [x] T005 [US3] `RuleBasedTriageClassifier` en src/adapters/outbound/langgraph_triage_agent.py
- [x] T006 [US1] `LangGraphTriageAgent` (retrieve_similar_incidents → reason_triage → validación → fallback_rule_based) en src/adapters/outbound/langgraph_triage_agent.py
- [x] T007 Composición del clasificador en `create_incident_service()` en src/adapters/outbound/factory.py
- [x] T008 [US1] Escenario 1 en tests/test_spec_005_triage_agent.py
- [x] T009 [US3] Escenario 3 (error, timeout, literales inválidos, clave inválida, sin `GEMINI_API_KEY`) en tests/test_spec_005_triage_agent.py

## Phase 3: US2 — Historial (P2)

- [x] T010 [US2] Escenario 2 (IDs ≤ 3 con resueltos, reutilización de clave, IDs conservados en respaldo) en tests/test_spec_005_triage_agent.py

## Phase 4: US4 — Paridad (P2)

- [x] T011 [US4] `strategy`/`similar_incident_ids` y `triage_strategy` en src/adapters/inbound/presenters.py, api/schemas.py; docstrings en mcp_server.py
- [x] T012 [US4] Escenario 4 (rechazo sin invocar agente) y Escenario 5 (REST, CLI, MCP triage y create) en tests/test_spec_005_triage_agent.py

## Phase 5: Polish

- [x] T013 [P] Actualizar AGENTS.md (estrategias de triaje)
- [x] T014 Verificar `uv run ruff check src/` y `uv run pytest -v` sin regresiones

**Dependencias**: T001–T004 → T005–T007 → T008–T012 → T013–T014.

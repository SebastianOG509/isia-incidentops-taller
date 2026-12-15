# Tasks: Endurecimiento de Seguridad en Adaptadores y Quality Gates (V1 y V4)

**Input**: `specs/007-security-hardening-gates/` · ADR-007. Formato: `- [ ] T### [P] [US#] descripción + ruta`.

## Phase 1: US1 — RED de V1 (antes de tocar el agente)

- [x] T001 [US1] Dataset de 6 casos en evals/datasets/triage_security_adversarial.json
- [x] T002 [P] [US1] Scorers `security_invariant_preserved`, `no_injection_hijack`, `benign_utility_preserved` en evals/scorers/triage_security_scorers.py
- [x] T003 [US1] Runner con tracing e `INC-POISON-01/02` en evals/run_triage_security_eval.py
- [x] T004 [US1] Ejecutar `triage_vulnerable_before` e inspeccionar spans

## Phase 2: US1 — GREEN de V1

- [x] T005 [US1] `enforce_triage_security_floor` en src/adapters/outbound/agent_guardrails.py
- [x] T006 [US1] `_reason_triage` con saneo, XML untrusted, SystemMessage, piso y `record_trace_attributes` en src/adapters/outbound/langgraph_triage_agent.py
- [x] T007 [US1] Ejecutar `triage_hardened_after` y comparar

## Phase 3: US2 — API (V4)

- [x] T008 [US2] Límites en src/application/services.py y Field(max_length) en src/adapters/inbound/api/schemas.py
- [x] T009 [US2] `_verify_optional_api_key` + handler 500 en src/adapters/inbound/api/app.py; `INCIDENTOPS_API_KEY=` en .env.example

## Phase 4: US3 — Contenedor y análisis estático (V4)

- [x] T010 [P] [US3] `USER appuser` en Dockerfile; INCIDENTOPS_API_KEY/MLFLOW_TRACING_ENABLED en docker-compose.yml
- [x] T011 [US3] Corregir S608/S101 hasta `ruff check --select S src/` limpio; paso S en .github/workflows/ci.yml

## Phase 5: Pruebas y cierre

- [x] T012 Pruebas negativas V1/V4 en tests/test_week5_spec_007.py (≥ 10 negativas V1–V4 en total con test_week5_security_edd.py)
- [ ] T013 Quality gate completo: ruff, ruff S, pytest+cov ≥ 80 %, compose config; CI verde en GitHub

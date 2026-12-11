# Tasks: Evaluación del Agente de Triaje frente al Motor de Reglas

**Input**: `specs/006-triage-agent-evals/` (spec.md, plan.md) · ADR-006
**Tests**: obligatorios y 100 % offline. Formato: `- [ ] T### [P] [US#] descripción + ruta`.

## Phase 1: US1 — Referencia (P1)

- [x] T001 [US1] Golden de 10 casos (P0–P3, 4 equipos; IDs originales para evitar fuga) en evals/datasets/triage_golden.json
- [x] T002 [US1] Escenario 1 (estructura y cobertura del golden) en tests/test_week4_triage_evals.py

## Phase 2: US2 — Exactitud determinista (P1)

- [x] T003 [P] [US2] `severity_exact_match`, `team_exact_match`, `domain_contract_and_strategy` en evals/scorers/triage_scorers.py
- [x] T004 [US2] Escenarios 2 y 3 en tests/test_week4_triage_evals.py

## Phase 3: US3 — Juez (P2)

- [x] T005 [US3] `build_triage_rationale_judge` (solo `{{ inputs }}`/`{{ outputs }}`, `generate_rationale_first`) en evals/scorers/triage_scorers.py
- [x] T006 [US3] Escenario 4 (construcción offline, `GEMINI_JUDGE_MODEL`) en tests/test_week4_triage_evals.py

## Phase 4: US4 — Comparación (P1)

- [x] T007 [US4] `load_triage_dataset`, `make_predict_fn`, corridas `triage_rules_baseline`/`triage_langgraph_agent`, `--skip-judge` en evals/run_triage_eval.py
- [x] T008 [US4] Escenario 5 (predict_fn y construcción de corridas con dobles, sin red) en tests/test_week4_triage_evals.py
- [x] T009 Corrida en vivo y reporte con `evals.inspect_eval`

## Phase 5: Polish

- [x] T010 [P] Actualizar AGENTS.md y README (evals)
- [x] T011 Verificar `uv run ruff check src/ evals/ tests/` y `uv run pytest -v`; `git diff --stat src/` vacío

**Dependencias**: T001 → T003/T005 → T007 → T009; pruebas junto a cada fase.

# Implementation Plan: Evaluación del Agente de Triaje frente al Motor de Reglas

**Branch**: `006-triage-agent-evals` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: `specs/006-triage-agent-evals/spec.md` · Decisión: ADR-006 · Constitución v2.1.0

## Summary

Suite de evaluación de triaje en `evals/` que reutiliza la infraestructura de la Práctica (perfil `eval`, corpus
sembrado en `db-eval`, throttling para nivel gratuito, agregación de medias del juez e inspector), con un golden de
10 casos, 3 scorers deterministas + 1 juez LLM y un runner con dos corridas nombradas. Sin cambios en `src/`.

## Technical Context

**Language/Version**: Python (uv) · **Dependencias**: ya instaladas (`mlflow` 3.18)
**Storage**: `db-eval` (pgvector) vía `prepare_eval_environment()`; MLflow con SQLite en el contenedor `mlflow`
**Testing**: `tests/test_week4_triage_evals.py` 100 % offline (scorers llamados directamente, juez solo construido)
**Constraints**: cuota gratuita de Gemini → `configure_free_tier_throttling()`; `src/` intacto

## Constitution Check

| Principio | Cumplimiento |
| :--- | :--- |
| II. Hexagonal | `evals/` consume `src/`; `mlflow` sigue baneado en domain/application/inbound (TID251). ✅ |
| VI. IA tras puertos | Se evalúan los dos `TriageClassifierPort` reales sin tocarlos. ✅ |
| VII. Evaluación | Base `*_eval` aislada, scorers deterministas + juez con modelo distinto del agente, pruebas offline, auditoría humana en Reto 3. ✅ |

## Decisiones técnicas (research condensado)

- **Sin fuga del corpus al agente**: los casos basados en INC-1001…INC-1010 conservan su `incident_id`, así el
  agente excluye su propio registro al consultar el historial (`exclude_incident_id`). Si se les diera un ID nuevo,
  recuperaría su copia exacta del corpus (similitud ≈ 1) y copiaría la etiqueta: la métrica mediría memorización.
- **Juez solo de calidad** (clarify Q2): las instrucciones usan únicamente `{{ inputs }}` y `{{ outputs }}`; no se le
  pasan las expectativas para que no evalúe exactitud.
- **Línea base**: `RuleBasedTriageClassifier(strategy="heuristic_baseline")` (la guía nombra el parámetro
  `strategy_name`; en nuestro código es `strategy`). Por diseño puntúa "no" en contrato/estrategia.
- **Agente**: `LangGraphTriageAgent(store_db_eval, RuleBasedTriageClassifier("heuristic_fallback"), repo_db_eval)`;
  `predict_fn` decorado con `@mlflow.trace` (lección de la Práctica: si no, la traza raíz es la llamada a Gemini).
- **Reutilización**: `prepare_eval_environment`, `configure_free_tier_throttling`, `log_missing_means` y
  `render_experiment_markdown` de la Práctica; `DEFAULT_JUDGE_MODEL` compartido.

## Modelo y contratos

- `evals/datasets/triage_golden.json`: `[{case_id, inputs{incident_id, raw_text}, expectations{severity,
  recommended_team, expected_agent_strategy, notes}}]`.
- `predict_fn(incident_id, raw_text) -> {severity, component, recommended_team, duplicate_group_key, strategy,
  similar_incident_ids, rationale}`.

## Project Structure

```text
evals/datasets/triage_golden.json     # NUEVO
evals/scorers/triage_scorers.py       # NUEVO
evals/run_triage_eval.py              # NUEVO
tests/test_week4_triage_evals.py      # NUEVO
```

**Structure Decision**: misma estructura de `evals/` de la Práctica; ningún archivo de `src/`.

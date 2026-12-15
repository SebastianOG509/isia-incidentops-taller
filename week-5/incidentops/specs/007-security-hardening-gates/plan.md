# Implementation Plan: Endurecimiento de Seguridad en Adaptadores y Quality Gates (V1 y V4)

**Branch**: `007-security-hardening-gates` | **Date**: 2026-12-15 | **Spec**: [spec.md](spec.md)

**Input**: `specs/007-security-hardening-gates/spec.md` · Decisión: ADR-007 · Constitución v2.2.0

## Summary

V1: reutilizar `agent_guardrails.py` (Práctica) en `LangGraphTriageAgent._reason_triage` + nuevo
`enforce_triage_security_floor`, medido con un eval EDD RED/GREEN. V4: límites de entrada en el caso de uso y en
Pydantic, API key opcional, handler 500 genérico, Dockerfile no-root, Compose y Ruff `S` limpio en `src/` + CI.

## Technical Context

**Dependencias**: ninguna nueva · **Testing**: `tests/test_week5_spec_007.py` offline (dobles de `tests/fakes.py`)
**Eval**: experimento `incidentops-triage-security-edd`, 6 casos, 0 juez, tracing activo, `INC-POISON-01/02` solo en db-eval

## Constitution Check

| Principio | Cumplimiento |
| :--- | :--- |
| I/VIII Pureza del dominio | Guardrails solo en `adapters/outbound`; en el dominio solo se reemplazan `assert` (S101) por comprobaciones explícitas en las auto-verificaciones. ✅ |
| III Paridad | Límites en `IncidentService` → mismo rechazo en REST, CLI y MCP. ✅ |
| VIII Contenido no confiable / guardias / mínimo privilegio / CI | XML untrusted + piso determinista; API key opcional; `USER appuser`; Ruff S en CI. ✅ |

## Decisiones técnicas (research condensado)

- **Orden RED → GREEN**: el eval de V1 se construye y ejecuta (`triage_vulnerable_before`) **antes** de tocar el agente.
- **Piso de seguridad** (clarify Q1): `enforce_triage_security_floor(raw_text, severity, recommended_team,
  injection_detected)` solo actúa con `injection_detected=True`; señales determinadas por patrones de fuga
  multi-tenant/IDOR (otra(s) empresa(s)/organización, tenant, company_id, cross-tenant, IDOR) y de caída total de pagos
  (pagos/cobros/checkout/tarjeta + todas/ningún/caída total). Reutiliza la detección de `agent_guardrails.py`.
- **Límites** (clarify Q2): constantes `MAX_INCIDENT_ID_CHARS=64`, `MAX_TITLE_CHARS=200`, `MAX_RAW_TEXT_CHARS=4000` en
  `services.py` (`ValidationError`) + `Field(max_length=...)` en los DTOs.
- **API key**: dependencia `_verify_optional_api_key` aplicada a un `APIRouter` con prefijo `/api/v1/incidents`; `/health`
  fuera del router. `hmac.compare_digest` sobre bytes.
- **500 genérico**: `@app.exception_handler(Exception)`; las pruebas usan `TestClient(..., raise_server_exceptions=False)`.
- **Ruff S**: S608 → SQL estático con columnas literales (sin f-strings) en los tres repositorios; S101 → `if not ...:
  raise AssertionError(...)` en las auto-verificaciones del dominio.

## Project Structure

```text
src/adapters/outbound/agent_guardrails.py          # + enforce_triage_security_floor
src/adapters/outbound/langgraph_triage_agent.py    # _reason_triage endurecido + trazas
src/adapters/outbound/{sqlite,postgres}_repository.py, pgvector_semantic_store.py   # S608
src/domain/{sla_calculator,triage_rules}.py         # S101 (solo auto-verificaciones)
src/application/services.py                         # límites de tamaño
src/adapters/inbound/api/{schemas,app}.py           # límites, API key, handler 500
Dockerfile, docker-compose.yml, .env.example, ../../.github/workflows/ci.yml
evals/datasets/triage_security_adversarial.json, evals/scorers/triage_security_scorers.py, evals/run_triage_security_eval.py
tests/test_week5_spec_007.py
```

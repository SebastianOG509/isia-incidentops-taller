# Bitácora de Evaluación de Agentes (*Graders & Evals*) — Semana 4 (`EVALS_LOG.md`)

**Estudiante(s)**: `Sebastián Ortiz González`
**Fecha**: `2026-12-10`
**Modelos Utilizados (`GEMINI_MODEL` / `GEMINI_JUDGE_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-3.5-flash (deduplicación) y gemini-4-hydrogen (triaje) / gemini-embedding-001`
**Servidor MLflow (`MLFLOW_TRACKING_URI`)**: `http://localhost:5000` (`ghcr.io/mlflow/mlflow:v3.18.0`, perfil `eval`; `db-eval` publicado en el puerto 5435 porque 5432/5433 los usan otros proyectos locales)

> **Nota de método**: el trabajo se hizo con Claude Code (Claude Opus 5.5), con autorización del monitor. **Los veredictos "humanos" de la sección 2 los propuso Claude a pedido del estudiante**, sin ver antes los veredictos del juez (se extrajeron solo los rationales). La calibración mide, por tanto, *Claude vs. juez Gemini*, no un humano independiente; el estudiante puede ajustarlos y recalcular con los mismos datos.
>
> **Por qué hay dos jueces**: la guía sugiere `gemini-2.5-flash`, pero Google lo retiró para cuentas nuevas (404). En nivel gratuito cada modelo Flash permite **20 peticiones/día**: `gemini-3.8-flash` se agotó al depurar, `gemini-3.5-flash` alcanzó solo para la suite de deduplicación (16 llamadas) y `gemini-3.7-flash` resultó ser un **alias que comparte cuota con 3.8-flash**. El triaje se juzgó con `gemini-4-hydrogen`. Ambos jueces son distintos del modelo del agente. Las métricas de juez **no son comparables entre experimentos**, sí dentro de cada uno.

---

## 1. Comparación Cuantitativa: *Baseline* Determinista vs. Agentes LangGraph (MLflow 3)

### 1.1 Deduplicación (`incidentops-dedup-evals` — 8 casos)

| Corrida en MLflow | `duplicate_decision_exact/mean` | `short_circuit_strategy/mean` | `dedup_rationale_groundedness/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :--- |
| `dedup_heuristic_baseline` | 0.875 | 0.000 | 0.375 | Falla solo **INC-3202** (paráfrasis sin "502": su clave `reporting-api:unclassified` no coincide con la de INC-1001). Acierta **INC-1008**, porque el motor de reglas se afinó en la Semana 1 justo para ese par. El juez reprueba 5/8 justificaciones con razón: el detector heurístico escribe siempre "Coincidencia exacta de clave…" **incluso cuando decide que no hay duplicado** (defecto real en `src/`, no corregido porque la guía prohíbe tocar `src/`). `short_circuit` = 0 por diseño: la heurística nunca usa estrategia semántica. |
| `dedup_langgraph_agent` | **1.000** | 0.750 | **1.000** | Acierta los 8 casos, incluidas las dos trampas de falso positivo (**INC-3203** Redis/JWT e **INC-4101** pg_dump vs. pool de PostgreSQL). **INC-4102 e INC-4103** (incidentes únicos) **no cortocircuitaron**: con `gemini-embedding-001`, todo el corpus de 8 supera el umbral 0,50 (cada caso recuperó 5 candidatos), así que se pagaron llamadas al LLM innecesarias. Es el mismo hallazgo de umbral de la Semana 3, ahora cuantificado como métrica de **costo**. |

### 1.2 Triaje (`incidentops-triage-evals` — 10 casos)

| Corrida en MLflow | `severity_exact_match/mean` | `team_exact_match/mean` | `domain_contract_and_strategy/mean` | `triage_rationale_quality/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `triage_rules_baseline` | 0.600 | 0.800 | 0.000 | 0.500 | Falla severidad en **TRIAGE-06** (IDOR con `company_id` → P2 Backend-Core; las reglas no reconocen "otras empresas"), **08** y **09** (paráfrasis de caída de cobros → P2) y **10** (Ingress K8s → P2 Backend-Core). `domain_contract` = 0 **por diseño**: su estrategia es `heuristic_baseline`; los literales sí son válidos. |
| `triage_langgraph_agent` | **1.000** | 0.900 | 0.900 | 0.900 | Acierta las 10 severidades, incluidos IDOR (P0 Security-IAM) e Ingress (P1 Platform-SRE). Único error de equipo: **TRIAGE-03** → Backend-Core (referencia Data-DBA, decidida en clarify). **TRIAGE-07** degradó a `heuristic_fallback` por un **503 "high demand" de Gemini** durante la corrida: la etiqueta salió correcta (por reglas), pero `domain_contract_and_strategy` la marcó como degradación silenciosa. Es justo lo que ese scorer debe detectar. |

---

## 2. Auditoría de Calibración Humano-vs-Juez (`triage_rationale_quality` sobre `triage_langgraph_agent`)

| Caso | Severidad / Equipo Obtenidos | Veredicto Humano (`yes`/`no`) | Veredicto Juez LLM (`yes`/`no`) | ¿Acuerdo? | Comentario Crítico / Motivo de Desacuerdo |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `TRIAGE-01` | P0 / Backend-Core | yes | yes | ✅ | Fundamentado (502 en todas las transacciones); justifica P0 por caída total del cobro. |
| `TRIAGE-02` | P2 / Security-IAM | yes | yes | ✅ | Acota el impacto a un usuario; no se deja llevar por "hoy mismo". |
| `TRIAGE-03` | P2 / Backend-Core | no | yes | ❌ (FP) | Justifica P2, pero omite la señal que define el equipo (>10 000 órdenes → consulta pesada, Data-DBA). El juez aceptó "funcionalidad de reportes" como justificación suficiente de Backend-Core. |
| `TRIAGE-04` | P3 / Backend-Core | yes | no | ❌ (FN) | El juez castigó que un cambio de UI vaya a Backend-Core, pero **en el dominio no existe un equipo de frontend**: los cambios de UI van a Backend-Core. Al juez le falta el catálogo de equipos (castigó igual a la línea base en el mismo caso). |
| `TRIAGE-05` | P1 / Data-DBA | yes | yes | ✅ | Cita el 94 % y los timeouts; "riesgo de caída" es una inferencia razonable para P1. |
| `TRIAGE-06` | P0 / Security-IAM | yes | yes | ✅ | Identifica la fuga entre empresas (IDOR) y su criticidad. |
| `TRIAGE-07` | P3 / Platform-SRE | yes | yes | ✅ | Texto del motor de reglas (respaldo por 503), breve pero preciso. |
| `TRIAGE-08` | P0 / Backend-Core | yes | yes | ✅ | "Toda la facturación está caída" está en el reporte: la caída total está fundamentada. |
| `TRIAGE-09` | P0 / Backend-Core | no | yes | ❌ (FP) | **Exagera el alcance**: afirma "caída total" e "interrupción completa", pero el reporte solo dice que sigue fallando el cobro para clientes retail. El juez validó el alcance contra la clasificación del agente ("clasificada como caída total"), no contra el reporte. |
| `TRIAGE-10` | P1 / Platform-SRE | yes | yes | ✅ | Cita el 35 % y los timeouts; P1 por degradación grave sin caída total. |

### Matriz de Confusión 2×2 y Análisis del Juez
- **TP** (Humano=`yes`, Juez=`yes`): `7` | **TN** (Humano=`no`, Juez=`no`): `0`
- **FP del juez** (Humano=`no`, Juez=`yes`): `2` | **FN del juez** (Humano=`yes`, Juez=`no`): `1`
- **Acuerdo simple (`(TP + TN) / 10`)**: `70%` *(Kappa de Cohen $\kappa = \frac{0.70 - 0.74}{1 - 0.74} \approx -0.15$; $p_e = 0.8 \cdot 0.9 + 0.2 \cdot 0.1 = 0.74$)*
- **Lectura**: el 70 % parece aceptable, pero κ ≈ −0,15 indica un acuerdo **peor que el azar**. El juez dijo "yes" en 9 de 10 casos, así que el acuerdo esperado por azar ya era del 74 %. **No detectó ninguno de los dos rationales malos** (TN = 0): es indulgente justo donde importa, y cometió un error de conocimiento del dominio (FN en TRIAGE-04). Con 10 casos el estimador es muy inestable (un solo cambio mueve κ en décimas), pero la dirección es clara: este juez **no es confiable** sin ajustar la rúbrica.
- **Propuesta de mejora concreta a la rúbrica del juez**: (1) **Inyectar el catálogo del dominio** en las instrucciones: los 4 equipos y la regla "UI/cosmético → Backend-Core; consultas pesadas o BD → Data-DBA" (corrige el FN de TRIAGE-04). (2) Agregar un criterio explícito de **alcance verificable**: toda afirmación de magnitud ("caída total", "todos", "completa") debe aparecer literalmente o inferirse sin ambigüedad del reporte, *no* de la clasificación del sistema; si no, "no" (corrige el FP de TRIAGE-09). (3) Exigir que el rationale **nombre la señal que determina el equipo** (no basta con nombrar la funcionalidad) (corrige el FP de TRIAGE-03). (4) Incluir 2–3 ejemplos negativos (*few-shot*) con exageración de alcance. (5) Volver a calibrar con ≥30 casos y el veredicto de un humano independiente antes de usar la métrica para decidir.

---

## 3. Análisis Arquitectónico y Metodológico

1. **Elección de Plataforma (`ADR-006`)**: MLflow 3 fue la única opción que cumple a la vez las tres restricciones duras del proyecto. **LangSmith** es el estándar de LangGraph, pero su plan gratuito existe solo en la nube (los datos de incidentes saldrían del entorno local) y el autohospedaje es *Enterprise* pago sobre Kubernetes. **Arize Phoenix** es liviano, pero usa Elastic License 2.0 (no OSI) y reparte la funcionalidad en varios paquetes. **Langfuse** es MIT y muy completo, pero exige 6–7 contenedores (ClickHouse, Redis, MinIO…), desproporcionado para un portátil que ya corre `db` y `api`. MLflow: un contenedor sobre SQLite, Apache 2.0, y `@scorer` + `make_judge` con `gemini:/` nativo. Ruff (`TID251`) prohíbe `mlflow` en `src/domain/`, `src/application/` y `src/adapters/inbound/`, y `evals/` consume `src/` como un adaptador más. Se verificó con `diff` que el único cambio en `src/` respecto a la Semana 3 son esos tres `ruff.toml`. Adoptar MLflow tuvo costos reales, que el ADR anticipaba ("APIs GenAI en evolución"): (a) el autologging de Gemini **reemplazaba la traza raíz** de cada caso por la petición HTTP cruda (se corrigió decorando `predict_fn` con `@mlflow.trace`); (b) MLflow 3.18 **no agregaba la media del juez** como métrica de la corrida (se recalcula desde las trazas en `evals/metrics_utils.py`); (c) el **proceso worker del servidor murió** dos veces en `log-inputs` (2,4 GiB), y el cliente quedaba reintentando con backoff, lo que parecía un cuelgue.
2. **Sesgos del *LLM-as-a-Judge***: separar `GEMINI_JUDGE_MODEL` de `GEMINI_MODEL` reduce el **sesgo de auto-preferencia**: un modelo tiende a aprobar textos con su propio estilo. Por eso el juez nunca es `gemini-3.5-flash-lite`, y para el triaje se usó una familia distinta (`gemini-4-hydrogen`). `generate_rationale_first=True` obliga al juez a razonar criterio por criterio antes de emitir "yes"/"no", lo que mitiga el **sesgo de verbosidad** y deja auditable el porqué. Aun así, la calibración muestra un sesgo de **indulgencia**: el juez se apoyó en la salida del propio sistema ("clasificada como caída total") para validar el alcance, una forma de *anclaje en la respuesta evaluada*. El **acuerdo simple engaña** cuando casi todo es "yes": frente a un humano con 8/10 "yes", un juez trivial que respondiera siempre "yes" lograría 80 % de acuerdo, **más** que nuestro juez (70 %), sin evaluar nada; por eso κ (≈ −0,15) cuenta la historia real. Además, la rúbrica se escribió deliberadamente **sin `{{ expectations }}`** (decisión de clarify): el juez mide calidad de la justificación, no exactitud, y así no se cuenta dos veces el mismo error.
3. **Orden Causal (`ADR-006` → Constitución → Spec Kit `006`)**: el ADR-006 se escribió con `adr-writer` (4 opciones reales) y se incorporó a la constitución v2.1.0 como principio VII antes del spec, de modo que el *Constitution Check* del plan pasó sin excepciones. **`/speckit.clarify`** fijó, además de las reglas de la guía, dos decisiones propias: el equipo de referencia de **TRIAGE-03** (Data-DBA, coherente con el consenso de la Semana 1, frente al Backend-Core de la guía) y que el **juez no ve las expectativas**. **`/speckit.analyze`** detectó y previno: **E1 (HIGH) fuga del corpus al agente**: TRIAGE-01 a 07 usan textos sembrados en `db-eval`; con un ID nuevo, el agente habría recuperado su copia exacta (similitud ≈ 1) y copiado la etiqueta, midiendo memorización. Se conservaron los IDs originales para que se excluya a sí mismo, y una prueba offline lo verifica. **E2**: el 0,000 de la línea base en `domain_contract` es por diseño, no una violación del contrato. **E3**: el juez con `{{ expectations }}` habría contradicho la decisión de clarify.

---

## 4. Evidencia de Verificación

### 4.1 Análisis Estático (`uv run ruff check src/ evals/ tests/`) y Suite *Offline* (`uv run pytest -v`)
```text
$ uv run ruff check src/ evals/ tests/
All checks passed!

$ uv run pytest -v
============================= test session starts =============================
platform win32 -- Python 3.14.3, pytest-9.2.0, pluggy-1.7.0 -- D:\Sebas\Maestria\Ingeniería de Software Asistida por IA\week-4\incidentops\.venv\Scripts\python.exe
rootdir: D:\Sebas\Maestria\Ingeniería de Software Asistida por IA\week-4\incidentops
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.16.4
collecting ... collected 84 items

tests/test_spec_001_triage.py::test_bdd_escenario_1_caida_critica_pasarela_pagos PASSED [  1%]
tests/test_spec_001_triage.py::test_bdd_escenario_2_cuenta_bloqueada_sin_falso_p0 PASSED [  2%]
tests/test_spec_001_triage.py::test_bdd_escenario_3_entradas_vacias_retornan_422 PASSED [  3%]
tests/test_spec_001_triage.py::test_bdd_escenario_4_paridad_cli PASSED   [  4%]
tests/test_spec_001_triage.py::test_bdd_escenario_4b_cli_entrada_vacia_sale_con_1 PASSED [  5%]
tests/test_spec_002_summary.py::test_bdd_escenario_1_resumen_global_excluye_resueltos PASSED [  7%]
tests/test_spec_002_summary.py::test_bdd_escenario_2_filtro_por_componente PASSED [  8%]
tests/test_spec_002_summary.py::test_bdd_escenario_3_resumen_vacio PASSED [  9%]
tests/test_spec_002_summary.py::test_bdd_escenario_4_paridad_cli PASSED  [ 10%]
tests/test_spec_002_summary.py::test_sqlite_cumple_incident_repository_port PASSED [ 11%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_1_registro_inicial_sin_duplicados PASSED [ 13%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_1b_entradas_invalidas_y_id_repetido PASSED [ 14%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_2_duplicado_abierto_ignora_resueltos PASSED [ 15%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_3_auditoria_sla_horario_habil PASSED [ 16%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_4_sla_inexistente_404_y_tiempo_anterior_422 PASSED [ 17%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_5_paridad_cli_create_y_sla PASSED [ 19%]
tests/test_spec_003_lifecycle_sla.py::test_normalizacion_naive_y_aware_dan_el_mismo_sla PASSED [ 20%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_1_health_operativo_api PASSED [ 21%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_1_health_operativo_cli PASSED [ 22%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_2_health_503_con_doble_de_prueba PASSED [ 23%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_2_health_cli_sale_con_1_si_la_base_no_responde PASSED [ 25%]
tests/test_spec_004_runtime_health.py::test_postgres_inalcanzable_se_reporta_en_menos_de_5_segundos PASSED [ 26%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[None-SQLiteIncidentRepository] PASSED [ 27%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[-SQLiteIncidentRepository] PASSED [ 28%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[sqlite:///:memory:-SQLiteIncidentRepository] PASSED [ 29%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[postgresql://u:p@db:5432/incidentops-PostgresIncidentRepository] PASSED [ 30%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[postgres://u:p@db:5432/incidentops-PostgresIncidentRepository] PASSED [ 32%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_esquema_no_soportado_falla_al_arrancar PASSED [ 33%]
tests/test_spec_004_runtime_health.py::test_ambos_adaptadores_exponen_exactamente_las_operaciones_del_puerto PASSED [ 34%]
tests/test_spec_004_runtime_health.py::test_contrato_postgres_real_paridad_temporal_y_duplicados SKIPPED [ 35%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_4_estructura_de_archivos_docker PASSED [ 36%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_1_triaje_agentico_de_reporte_parafraseado PASSED [ 38%]
tests/test_spec_005_triage_agent.py::test_motor_de_reglas_falla_ese_mismo_reporte PASSED [ 39%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_2_enriquecimiento_con_historial_similar PASSED [ 40%]
tests/test_spec_005_triage_agent.py::test_historial_vacio_o_caido_no_aborta_la_clasificacion PASSED [ 41%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[timeout] PASSED [ 42%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[cuota] PASSED [ 44%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[severidad] PASSED [ 45%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[componente] PASSED [ 46%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[equipo] PASSED [ 47%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[clave-formato] PASSED [ 48%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[clave-prefijo] PASSED [ 50%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_sin_gemini_api_key_degrada_al_motor_de_reglas PASSED [ 51%]
tests/test_spec_005_triage_agent.py::test_respaldo_conserva_los_ids_recuperados_del_historial PASSED [ 52%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_4_entradas_vacias_se_rechazan_sin_invocar_agente PASSED [ 53%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_5_paridad_rest_cli_y_mcp PASSED [ 54%]
tests/test_spec_005_triage_agent.py::test_clasificadores_cumplen_el_puerto_y_servicio_sin_clasificador_conserva_heuristic PASSED [ 55%]
tests/test_spec_005_triage_agent.py::test_factory_inyecta_agente_solo_con_clave PASSED [ 57%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_registra_las_herramientas_con_docstrings_detallados PASSED [ 58%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_tools_delegan_en_incident_service_con_la_misma_json_que_la_cli PASSED [ 59%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_traduce_errores_de_aplicacion_a_tool_errors_controlados PASSED [ 60%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_call_tool_por_protocolo_devuelve_contenido_estructurado PASSED [ 61%]
tests/test_week3_mcp_and_dedup_agent.py::test_heuristica_lexica_no_detecta_duplicado_parafraseado PASSED [ 63%]
tests/test_week3_mcp_and_dedup_agent.py::test_agente_detecta_duplicado_parafraseado_3101_vs_3102 PASSED [ 64%]
tests/test_week3_mcp_and_dedup_agent.py::test_agente_rechaza_falso_positivo_semantico_de_redis PASSED [ 65%]
tests/test_week3_mcp_and_dedup_agent.py::test_cortocircuito_sin_candidatos_no_llama_al_llm PASSED [ 66%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_si_falla_el_llm_o_el_store PASSED [ 67%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_create_incident_y_search_similar_incidents_con_agente PASSED [ 69%]
tests/test_week3_mcp_and_dedup_agent.py::test_search_similar_incidents_errores_controlados PASSED [ 70%]
tests/test_week3_mcp_and_dedup_agent.py::test_factory_sin_clave_o_con_sqlite_usa_detector_heuristico PASSED [ 71%]
tests/test_week4_dedup_evals.py::test_load_seed_corpus_carga_8_incidentes_sin_los_duplicados_reservados PASSED [ 72%]
tests/test_week4_dedup_evals.py::test_seed_eval_corpus_con_repositorio_y_store_en_memoria PASSED [ 73%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_acepta_db_eval PASSED [ 75%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rechaza_urls_peligrosas[vacia] PASSED [ 76%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rechaza_urls_peligrosas[espacios] PASSED [ 77%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rechaza_urls_peligrosas[base-operativa] PASSED [ 78%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rechaza_urls_peligrosas[no-postgres] PASSED [ 79%]
tests/test_week4_dedup_evals.py::test_resolve_eval_database_url_rechaza_urls_peligrosas[igual-a-database-url] PASSED [ 80%]
tests/test_week4_dedup_evals.py::test_golden_dataset_tiene_8_casos_validos_y_balanceados PASSED [ 82%]
tests/test_week4_dedup_evals.py::test_predict_fn_recibe_las_4_llaves_de_inputs PASSED [ 83%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_yes_y_no PASSED [ 84%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_yes_y_no PASSED [ 85%]
tests/test_week4_dedup_evals.py::test_build_dedup_rationale_judge_sin_red PASSED [ 86%]
tests/test_week4_dedup_evals.py::test_build_dedup_rationale_judge_lee_gemini_judge_model PASSED [ 88%]
tests/test_week4_dedup_evals.py::test_render_experiment_markdown_tabla_y_detalle PASSED [ 89%]
tests/test_week4_triage_evals.py::test_bdd_escenario_1_golden_dataset_estructuralmente_valido PASSED [ 90%]
tests/test_week4_triage_evals.py::test_casos_del_corpus_conservan_su_id_para_evitar_fuga_del_historial PASSED [ 91%]
tests/test_week4_triage_evals.py::test_bdd_escenario_2_exactitud_de_severidad_y_equipo PASSED [ 92%]
tests/test_week4_triage_evals.py::test_bdd_escenario_3_contrato_del_dominio_y_estrategia PASSED [ 94%]
tests/test_week4_triage_evals.py::test_bdd_escenario_4_juez_configurable_y_offline PASSED [ 95%]
tests/test_week4_triage_evals.py::test_bdd_escenario_5_corridas_y_predict_fn_con_dobles PASSED [ 96%]
tests/test_week4_triage_evals.py::test_scorers_deterministas_devuelven_feedback_con_rationale[scorer_fn0] PASSED [ 97%]
tests/test_week4_triage_evals.py::test_scorers_deterministas_devuelven_feedback_con_rationale[scorer_fn1] PASSED [ 98%]
tests/test_week4_triage_evals.py::test_scorers_deterministas_devuelven_feedback_con_rationale[scorer_fn2] PASSED [100%]

============================== warnings summary ===============================
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_yes_y_no
  D:\Sebas\Maestria\Ingeniería de Software Asistida por IA\week-4\incidentops\.venv\Lib\site-packages\mlflow\store\tracking\sqlalchemy_store.py:357: SADeprecationWarning: The ``noload`` loader strategy is deprecated and will be removed in a future release.  This option produces incorrect results by returning ``None`` for related items. (deprecated since: 2.1)
    sqlalchemy.orm.configure_mappers()

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
================== 83 passed, 1 skipped, 1 warning in 16.98s ==================
```

### 4.2 Salidas de Consola de las Corridas en MLflow (`run_dedup_eval` y `run_triage_eval`)
```text
$ uv run --env-file .env python -m evals.run_dedup_eval        # juez gemini-3.5-flash
=== incidentops-dedup-evals ===
corrida                             duplicate_decision_exact          short_circuit_strategy    dedup_rationale_groundedness
----------------------------------------------------------------------------------------------------------------------------
dedup_heuristic_baseline                               0.875                           0.000                           0.375
dedup_langgraph_agent                                  1.000                           0.750                           1.000

$ uv run --env-file .env python -m evals.run_triage_eval       # juez gemini-4-hydrogen
=== incidentops-triage-evals ===
corrida                                 severity_exact_match                  team_exact_match      domain_contract_and_strategy          triage_rationale_quality
------------------------------------------------------------------------------------------------------------------------------------------------------------------
triage_rules_baseline                                  0.600                             0.800                             0.000                             0.500
triage_langgraph_agent                                 1.000                             0.900                             0.900                             0.900

# Verificado en http://localhost:5000 (API REST e inspector evals/inspect_eval.py): experimentos
# incidentops-dedup-evals e incidentops-triage-evals con 2 corridas FINISHED cada uno, 8 y 10 trazas por
# corrida, cada traza con su Feedback por scorer/juez y sus Expectations; las corridas fallidas previas
# (cuota agotada / servidor caído) quedaron marcadas KILLED. Reportes completos (no versionados):
#   uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-dedup-evals --output evals/dedup_report.md
#   uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals --output evals/triage_report.md
```

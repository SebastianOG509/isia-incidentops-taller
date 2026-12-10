# Bitácora de Agentes, RAG Semántico y MCP — Semana 3 (`TRIAGE_AGENT_LOG.md`)

**Estudiante(s)**: `Sebastián Ortiz González`
**Fecha**: `2026-12-01`
**Modelo Gemini Utilizado (`GEMINI_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-embedding-001 (768 dimensiones)`

> **Nota de método**: con autorización del monitor el desarrollo se hizo con Claude Code (Claude Opus 5.5). La "conversación separada" se sustituyó por un **cliente MCP oficial** (`mcp.ClientSession` sobre `stdio`, en [`evidence/mcp_live_client.py`](evidence/mcp_live_client.py)) que lanza `src.adapters.inbound.mcp_server` como subproceso, exactamente como lo hace un host (OpenCode / Claude Code), y que invoca las herramientas de `incidentops` en un proceso independiente de la sesión de desarrollo. A diferencia de un host con LLM, el orden de las llamadas lo fija el script y no un modelo que elija herramientas. Entorno en vivo: `pgvector/pgvector:pg16` en Docker (puerto 5434, porque el 5432 lo ocupa otro proyecto local) y Gemini real con la clave de `.env`, que no se versiona. Salidas completas en `evidence/`.

---

## 1. Comparación Empírica: Reglas Deterministas vs. Agente LangGraph de Triaje (Casos 1–6 vía MCP)

| Caso | Descripción Resumida | Clasificación Esperada | Salida `triage_rules.py` (Heurística) | Salida `LangGraphTriageAgent` (vía MCP) | `strategy` & `similar_incident_ids` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | 502 gateway de pagos | P0 · payments-gateway · Backend-Core | ✅ P0 · payments-gateway · Backend-Core · `payments-gateway:http-502` | ✅ P0 · payments-gateway · Backend-Core · `payments-gateway:http-502`; registrado como duplicado verificado de `INC-3201` | `langgraph_agent` · `[INC-3201, INC-3202, INC-3203]` |
| **2** | Checkout caído sin `"502"` | P0 · payments-gateway · Backend-Core | ❌ P2 · reporting-api · Backend-Core · `reporting-api:unclassified` | ✅ P0 · payments-gateway · Backend-Core; **reutilizó la clave histórica** `payments-gateway:http-502`; duplicado verificado de `INC-3202` | `langgraph_agent` · `[INC-3202, INC-T301, INC-3201]` |
| **3** | Cuenta personal bloqueada `"hoy"` | P2 · auth-identity · Security-IAM | ✅ P2 · auth-identity · Security-IAM (el falso positivo "hoy" ya se había corregido en la Semana 1) | ✅ P2 · auth-identity · Security-IAM · clave nueva `auth-identity:usuario-bloqueado` | `langgraph_agent` · `[INC-T301, INC-3202, INC-3201]` ⚠️ historial no relacionado (similitud 0,56) |
| **4** | Fuga entre empresas (`tenant_id`) | P0 · auth-identity · Security-IAM | ❌ P2 · reporting-api · Backend-Core · `reporting-api:unclassified` (la guía esperaba P3; nuestro motor da P2 sin clasificar) | ✅ **P0** · auth-identity · Security-IAM · `auth-identity:cross-tenant-data-exposure` | `langgraph_agent` · `[INC-3203, INC-3201, INC-T301]` ⚠️ historial no relacionado (0,57) |
| **5** | Cobro en carrito (similitud histórica) | P0/P1 · payments-gateway · Backend-Core | ❌ P2 · reporting-api · Backend-Core · `reporting-api:unclassified` | ✅ P0 · payments-gateway · Backend-Core · clave histórica `payments-gateway:http-502` | `langgraph_agent` · `[INC-T302, INC-3202, INC-3201]` (caso 2 incluido; similitud 0,75–0,82) |
| **6** | Ejecución sin `GEMINI_API_KEY` (*Fallback*) | Respuesta válida, sin fallar | Igual a la heurística del caso 2 (P2 · reporting-api · unclassified) | ✅ No falla: CLI exit 0 y servidor MCP responden; reporte 502 → P0 · payments-gateway | `heuristic_fallback` · `[]` |

**Lectura**: el agente acertó 6/6 contra 3/6 del motor de reglas. Las tres fallas de las reglas son las previstas por ADR-005: dos paráfrasis (2 y 5) y un IDOR (4) que caen en la regla genérica `unclassified`. El caso 6 muestra el costo del respaldo: sin IA vuelve el comportamiento de reglas, con sus falsos negativos, pero el servicio nunca se cae.

---

## 2. Arquitectura Agéntica, Recuperación Semántica y MCP

1. **MCP como Adaptador Primario Hexagonal**: `mcp_server.py` es un tercer adaptador primario, igual que FastAPI y Typer. Obtiene `IncidentService` de `create_incident_service()`, la única raíz de composición, y serializa con los mismos `presenters.py` que la CLI. Por eso la prueba de paridad del escenario 5 compara REST, CLI y MCP con un simple `==`. No contiene reglas: solo traduce argumentos (fechas ISO) y errores de aplicación a `ToolError` con código (`422`/`404`/`409`/`503`). Ruff (`TID251`) impide importar `mcp`, `langgraph`, `langchain_*` o `pgvector` desde `src/domain/` y `src/application/`, e impide que los adaptadores primarios importen agentes o stores concretos. Sobre **stdio**: el host y el servidor intercambian tramas JSON-RPC por stdout, así que un solo `print` mezclaría texto con el protocolo y el cliente no podría parsear la respuesta. Todo log va a `sys.stderr`. En la evidencia del Bloque 1.3 hay 13 líneas de log en stderr y la sesión MCP siguió intacta. Los docstrings largos no son decoración: el host los recibe como `description` en `tools/list`. En el docstring de `search_similar_incidents` dejé explícito que "alta similitud NO implica duplicado" para que el LLM host no los confunda.
2. **RAG sobre Historial de Incidentes vs. Búsqueda Pura**: el nodo `retrieve_similar_incidents` aporta **consistencia**, no la clasificación en sí. El caso 2 lo muestra: el agente no inventó una clave nueva, sino que reutilizó `payments-gateway:http-502` del historial, y gracias a eso el incidente queda agrupado con los anteriores. Para lograrlo, además del ID recuperado en pgvector, el agente consulta la clasificación persistida de cada similar (severidad, equipo, clave) a través de `IncidentRepositoryPort`. La diferencia con el patrón *Retrieve + Verify* del agente de duplicados es el rol del historial. Allí lo recuperado **es la respuesta candidata** y el LLM la verifica (acepta o rechaza IDs, con cortocircuito si no hay candidatos). En el triaje el historial es **contexto**: el LLM decide aunque no haya similares, y la recuperación nunca puede bloquear la decisión. **Hallazgo crítico**: con `gemini-embedding-001` el umbral 0,45 fijado en la spec es demasiado bajo. Los textos sin relación dieron 0,56–0,58 y los relacionados 0,75–0,82, así que en los casos 3 y 4 el agente recibió tres incidentes de pagos como "similares". Gemini los ignoró y clasificó bien, pero esos IDs aparecen en `similar_incident_ids` y confunden al operador. Recomendación para una iteración futura (requiere enmendar la spec): subir el umbral a ~0,65–0,70 o calibrarlo con un conjunto etiquetado.
3. **Resiliencia y *Fallback* Determinista**: con el nivel gratuito de Gemini los riesgos son concretos: cuota agotada (429), latencia variable, cortes, cambios de modelo (el SDK ya avisa que `gemini-3.5-flash-lite` ignora `temperature`) y salidas fuera del dominio. El respaldo los mitiga en tres capas: (a) sin clave, la fábrica ni siquiera construye el agente; (b) dentro del grafo, cualquier excepción o salida inválida (severidad, equipo, componente fuera de los 6, clave mal formada o con prefijo distinto al componente; 7 variantes probadas) va a `fallback_rule_based`; (c) un `try` final en `classify` cubre errores inesperados del propio grafo. También mitiga un riesgo de costo y calidad: las pruebas nunca llaman a la red. `/speckit.analyze` detectó (D1, HIGH) que si alguien carga `.env` en la terminal, como indica la guía, la suite heredada habría llamado a Gemini; un fixture autouse lo impide. El costo del respaldo se ve en el caso 6: vuelven los falsos negativos de las reglas. Por eso la respuesta siempre declara `strategy` y la tasa de `heuristic_fallback` debe monitorearse.
4. **Orden Causal (`ADR-005` → Constitución → Spec Kit)**: el ADR-005 (vía `adr-writer`) reemplazó parcialmente la regla "triaje exclusivamente determinista". La constitución pasó a **v2.0.0 (MAJOR)** porque se redefinió el principio I y se añadió el VI (IA tras puertos, con respaldo obligatorio y pruebas offline). Solo entonces se especificó el 005, y el *Constitution Check* del plan pasó sin excepciones. **`/speckit.clarify`** resolvió, además de lo fijado por la guía, tres ambigüedades reales: el formato de la clave de correlación (`componente:sintoma-kebab` con prefijo igual al componente, reutilizando la del historial; sin esto el agente habría fragmentado la deduplicación), los componentes permitidos (solo los 6 conocidos, para no romper los filtros del resumen H002) y si el respaldo conserva los `similar_incident_ids` (sí). **`/speckit.analyze`** validó la cobertura 5 escenarios ↔ pruebas y encontró: D1 (fuga de red en pruebas, HIGH), D2 (la spec 003 sigue diciendo que la clave la produce "exclusivamente el motor de triaje"; quedó desactualizada, la misma deriva que en la Semana 2), D3 (cambiar la clave cambia qué agrupa la heurística de duplicados) y D4 (el escenario 2 necesita consultar el repositorio, no solo el índice semántico).

**Observación de gobernanza**: la Práctica Guiada incorporó pgvector y LangGraph (agente de duplicados) **sin ADR**, por diseño de la guía, que reservaba el ADR para el Taller. Eso contradice la regla de la constitución v1.1.0 ("toda dependencia nueva justificada por spec, plan o ADR"). ADR-005 regulariza el triaje, pero la decisión del índice vectorial y del agente de duplicados sigue sin registrarse; queda como deuda para un ADR-006.

---

## 3. Evidencia de Verificación

### 3.1 Análisis Estático (`uv run ruff check src/`) y Suite de Pruebas (`uv run pytest -v`)
```text
$ uv run ruff check src/
All checks passed!

$ uv run pytest -v
============================= test session starts =============================
platform win32 -- Python 3.14.3, pytest-9.2.0, pluggy-1.7.0 -- D:\Sebas\Maestria\Ingeniería de Software Asistida por IA\week-3\incidentops\.venv\Scripts\python.exe
rootdir: D:\Sebas\Maestria\Ingeniería de Software Asistida por IA\week-3\incidentops
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.16.4
collecting ... collected 60 items

tests/test_spec_001_triage.py::test_bdd_escenario_1_caida_critica_pasarela_pagos PASSED [  1%]
tests/test_spec_001_triage.py::test_bdd_escenario_2_cuenta_bloqueada_sin_falso_p0 PASSED [  3%]
tests/test_spec_001_triage.py::test_bdd_escenario_3_entradas_vacias_retornan_422 PASSED [  5%]
tests/test_spec_001_triage.py::test_bdd_escenario_4_paridad_cli PASSED   [  6%]
tests/test_spec_001_triage.py::test_bdd_escenario_4b_cli_entrada_vacia_sale_con_1 PASSED [  8%]
tests/test_spec_002_summary.py::test_bdd_escenario_1_resumen_global_excluye_resueltos PASSED [ 10%]
tests/test_spec_002_summary.py::test_bdd_escenario_2_filtro_por_componente PASSED [ 11%]
tests/test_spec_002_summary.py::test_bdd_escenario_3_resumen_vacio PASSED [ 13%]
tests/test_spec_002_summary.py::test_bdd_escenario_4_paridad_cli PASSED  [ 15%]
tests/test_spec_002_summary.py::test_sqlite_cumple_incident_repository_port PASSED [ 16%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_1_registro_inicial_sin_duplicados PASSED [ 18%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_1b_entradas_invalidas_y_id_repetido PASSED [ 20%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_2_duplicado_abierto_ignora_resueltos PASSED [ 21%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_3_auditoria_sla_horario_habil PASSED [ 23%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_4_sla_inexistente_404_y_tiempo_anterior_422 PASSED [ 25%]
tests/test_spec_003_lifecycle_sla.py::test_bdd_escenario_5_paridad_cli_create_y_sla PASSED [ 26%]
tests/test_spec_003_lifecycle_sla.py::test_normalizacion_naive_y_aware_dan_el_mismo_sla PASSED [ 28%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_1_health_operativo_api PASSED [ 30%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_1_health_operativo_cli PASSED [ 31%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_2_health_503_con_doble_de_prueba PASSED [ 33%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_2_health_cli_sale_con_1_si_la_base_no_responde PASSED [ 35%]
tests/test_spec_004_runtime_health.py::test_postgres_inalcanzable_se_reporta_en_menos_de_5_segundos PASSED [ 36%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[None-SQLiteIncidentRepository] PASSED [ 38%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[-SQLiteIncidentRepository] PASSED [ 40%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[sqlite:///:memory:-SQLiteIncidentRepository] PASSED [ 41%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[postgresql://u:p@db:5432/incidentops-PostgresIncidentRepository] PASSED [ 43%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_seleccion_de_motor_por_database_url[postgres://u:p@db:5432/incidentops-PostgresIncidentRepository] PASSED [ 45%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_3_esquema_no_soportado_falla_al_arrancar PASSED [ 46%]
tests/test_spec_004_runtime_health.py::test_ambos_adaptadores_exponen_exactamente_las_operaciones_del_puerto PASSED [ 48%]
tests/test_spec_004_runtime_health.py::test_contrato_postgres_real_paridad_temporal_y_duplicados SKIPPED [ 50%]
tests/test_spec_004_runtime_health.py::test_bdd_escenario_4_estructura_de_archivos_docker PASSED [ 51%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_1_triaje_agentico_de_reporte_parafraseado PASSED [ 53%]
tests/test_spec_005_triage_agent.py::test_motor_de_reglas_falla_ese_mismo_reporte PASSED [ 55%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_2_enriquecimiento_con_historial_similar PASSED [ 56%]
tests/test_spec_005_triage_agent.py::test_historial_vacio_o_caido_no_aborta_la_clasificacion PASSED [ 58%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[timeout] PASSED [ 60%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[cuota] PASSED [ 61%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[severidad] PASSED [ 63%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[componente] PASSED [ 65%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[equipo] PASSED [ 66%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[clave-formato] PASSED [ 68%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_respaldo_automatico_ante_fallo_o_salida_invalida[clave-prefijo] PASSED [ 70%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_3_sin_gemini_api_key_degrada_al_motor_de_reglas PASSED [ 71%]
tests/test_spec_005_triage_agent.py::test_respaldo_conserva_los_ids_recuperados_del_historial PASSED [ 73%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_4_entradas_vacias_se_rechazan_sin_invocar_agente PASSED [ 75%]
tests/test_spec_005_triage_agent.py::test_bdd_escenario_5_paridad_rest_cli_y_mcp PASSED [ 76%]
tests/test_spec_005_triage_agent.py::test_clasificadores_cumplen_el_puerto_y_servicio_sin_clasificador_conserva_heuristic PASSED [ 78%]
tests/test_spec_005_triage_agent.py::test_factory_inyecta_agente_solo_con_clave PASSED [ 80%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_registra_las_herramientas_con_docstrings_detallados PASSED [ 81%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_tools_delegan_en_incident_service_con_la_misma_json_que_la_cli PASSED [ 83%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_traduce_errores_de_aplicacion_a_tool_errors_controlados PASSED [ 85%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_call_tool_por_protocolo_devuelve_contenido_estructurado PASSED [ 86%]
tests/test_week3_mcp_and_dedup_agent.py::test_heuristica_lexica_no_detecta_duplicado_parafraseado PASSED [ 88%]
tests/test_week3_mcp_and_dedup_agent.py::test_agente_detecta_duplicado_parafraseado_3101_vs_3102 PASSED [ 90%]
tests/test_week3_mcp_and_dedup_agent.py::test_agente_rechaza_falso_positivo_semantico_de_redis PASSED [ 91%]
tests/test_week3_mcp_and_dedup_agent.py::test_cortocircuito_sin_candidatos_no_llama_al_llm PASSED [ 93%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_heuristico_si_falla_el_llm_o_el_store PASSED [ 95%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_create_incident_y_search_similar_incidents_con_agente PASSED [ 96%]
tests/test_week3_mcp_and_dedup_agent.py::test_search_similar_incidents_errores_controlados PASSED [ 98%]
tests/test_week3_mcp_and_dedup_agent.py::test_factory_sin_clave_o_con_sqlite_usa_detector_heuristico PASSED [100%]

======================== 59 passed, 1 skipped in 7.32s ========================
```

### 3.2 Conexión `/mcp` y Respuestas en Conversación Separada de OpenCode
```text
/mcp → incidentops connected · 6 tools: triage_incident, create_incident, get_active_incidents_summary, evaluate_incident_sla, check_health, search_similar_incidents
>>> check_health({})
{
  "status": "ok",
  "database": "connected"
}
>>> create_incident({"incident_id": "INC-T302", "title": "Checkout sin poder finalizar compras", "raw_text": "Los usuarios no logran finalizar compras con tarjeta en el checkout de la tienda web; toda la facturación está caída desde hace 15 minutos."})
{
  "incident_id": "INC-T302",
  "title": "Checkout sin poder finalizar compras",
  "status": "OPEN",
  "created_at": "2026-12-01T17:28:48.757805",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "duplicate_group_key": "payments-gateway:http-502",
  "rationale": "[langgraph_agent] Caída total del flujo crítico de pagos afectando a todos los usuarios, impidiendo la facturación por completo.",
  "triage_strategy": "langgraph_agent",
  "similar_incident_ids": [
    "INC-3202",
    "INC-T301",
    "INC-3201"
  ],
  "is_duplicate": true,
  "duplicate_of": [
    "INC-3202"
  ],
  "duplicate_strategy": "langgraph_semantic_verified"
}
>>> triage_incident({"incident_id": "INC-T303", "raw_text": "Mi usuario personal quedó bloqueado tras 3 intentos fallidos y necesito entrar hoy mismo para descargar mi certificado."})
{
  "incident_id": "INC-T303",
  "severity": "P2",
  "component": "auth-identity",
  "recommended_team": "Security-IAM",
  "duplicate_group_key": "auth-identity:usuario-bloqueado",
  "rationale": "[langgraph_agent] El impacto está acotado a un solo usuario que se encuentra bloqueado tras varios intentos fallidos de acceso.",
  "consistency_ratio": 1.0,
  "strategy": "langgraph_agent",
  "similar_incident_ids": [
    "INC-T301",
    "INC-3202",
    "INC-3201"
  ]
}
>>> triage_incident({"incident_id": "INC-T304", "raw_text": "Al cambiar el parámetro tenant_id en el endpoint de facturas PDF se muestran documentos financieros de otras empresas."})
{
  "incident_id": "INC-T304",
  "severity": "P0",
  "component": "auth-identity",
  "recommended_team": "Security-IAM",
  "duplicate_group_key": "auth-identity:cross-tenant-data-exposure",
  "rationale": "[langgraph_agent] La exposición de datos financieros entre diferentes empresas constituye una vulnerabilidad cross-tenant crítica que requiere acción inmediata de seguridad.",
  "consistency_ratio": 1.0,
  "strategy": "langgraph_agent",
  "similar_incident_ids": [
    "INC-3203",
    "INC-3201",
    "INC-T301"
  ]
}
>>> triage_incident({"incident_id": "INC-T305", "raw_text": "Sigue fallando el cobro en carrito para clientes retail, mismo síntoma en checkout."})
{
  "incident_id": "INC-T305",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "duplicate_group_key": "payments-gateway:http-502",
  "rationale": "[langgraph_agent] El cobro en el carrito está completamente caído para los clientes retail, lo que representa una caída total de un flujo crítico.",
  "consistency_ratio": 1.0,
  "strategy": "langgraph_agent",
  "similar_incident_ids": [
    "INC-T302",
    "INC-3202",
    "INC-3201"
  ]
}

# --- Caso 6: sin GEMINI_API_KEY (CLI y servidor MCP) ---
$ GEMINI_API_KEY="" uv run python -m src.adapters.inbound.cli triage --incident-id INC-T306 --raw-text "Los usuarios no logran finalizar compras con tarjeta en el checkout de la tienda web; toda la facturación está caída desde hace 15 minutos."
{
  "incident_id": "INC-T306",
  "severity": "P2",
  "component": "reporting-api",
  "recommended_team": "Backend-Core",
  "duplicate_group_key": "reporting-api:unclassified",
  "rationale": "[unclassified] Sin señales de impacto reconocidas: requiere revisión manual.",
  "consistency_ratio": 0.0,
  "strategy": "heuristic_fallback",
  "similar_incident_ids": []
}
(exit 0)

$ GEMINI_API_KEY="" (servidor MCP sin clave) triage_incident(INC-T306b, "URGENTE: ... HTTP 502 ...")
{
  "incident_id": "INC-T306b",
  "severity": "P0",
  "component": "payments-gateway",
  "recommended_team": "Backend-Core",
  "duplicate_group_key": "payments-gateway:http-502",
  "rationale": "[payments-total-outage] Caída total del flujo de cobro: pérdida de ingresos inmediata.",
  "consistency_ratio": 1.0,
  "strategy": "heuristic_fallback",
  "similar_incident_ids": []
}

# --- Similitud coseno real del historial (casos 3, 4 y 5; umbral 0.45) ---
[('INC-T301', 0.5677), ('INC-3202', 0.5627), ('INC-3201', 0.5614)]
[('INC-3203', 0.5772), ('INC-3201', 0.566), ('INC-T301', 0.5656)]
[('INC-T302', 0.8171), ('INC-3202', 0.8133), ('INC-3201', 0.7501)]
```

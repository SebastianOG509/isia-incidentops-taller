# ADR-006: Plataforma de evaluación de agentes — MLflow 3 autohospedado en un perfil de contenedores aislado

- **Estado**: Aceptado
- **Fecha**: 2026-12-10
- **Autor(es)**: Sebastián Ortiz González
- **Reemplaza a**: —

---

## 1. Contexto y Problema

Desde ADR-005 IncidentOps tiene dos agentes LangGraph (deduplicación y triaje) cuyo comportamiento no es determinista: depende de los embeddings, del prompt, del modelo y del historial recuperado. Las pruebas unitarias con dobles verifican que el grafo esté bien cableado, pero no miden la **calidad** del sistema completo ni permiten comparar el agente contra el motor determinista, ni detectar regresiones al cambiar de modelo o de umbral. La primera medición de la Semana 3 ya mostró, por ejemplo, que el umbral de similitud recupera historial no relacionado, algo que ninguna prueba unitaria había detectado.

La decisión estructural es **sobre qué plataforma y con qué topología se ejecutan, registran y comparan las evaluaciones de los agentes**.

Restricciones vigentes:
- La Constitución exige que el núcleo hexagonal (`src/domain/`, `src/application/`) y los adaptadores primarios no dependan de librerías de evaluación.
- Las evaluaciones necesitan PostgreSQL con pgvector real, pero **nunca** pueden escribir en la base operativa `db`.
- El proyecto es académico y local: sin licencias pagas ni cuentas en servicios externos obligatorias, y debe correr en un portátil junto a los contenedores existentes (ADR-004).
- El LLM disponible es Gemini en nivel gratuito; el juez debe poder configurarse con un modelo distinto al del agente.

---

## 2. Opciones Consideradas

1. **Opción A — MLflow 3 autohospedado** (`ghcr.io/mlflow/mlflow:v3.18.0`, un contenedor sobre volumen SQLite, bajo `profiles: ["eval"]` junto a una base `db-eval` dedicada):
   - *Ventajas*: un solo contenedor liviano y sin cuentas externas; licencia Apache 2.0 sin funciones bloqueadas; SDK unificado (`mlflow.genai.evaluate`, `@scorer` deterministas y `make_judge` con proveedor `gemini:/` nativo usando `GEMINI_API_KEY`); trazas por caso con la evaluación de cada scorer adjunta; comparación de corridas en la UI.
   - *Desventajas*: dependencia Python pesada (decenas de paquetes) en el entorno de desarrollo; las APIs GenAI de MLflow 3 evolucionan rápido (al adoptarlo se vio que no agregaba la media del juez y que el autologging de Gemini reemplazaba la traza raíz); el tracking en SQLite no sirve para un equipo grande ni para alta concurrencia.
2. **Opción B — LangSmith** (con `openevals` / `agentevals`):
   - *Ventajas*: es el estándar nativo del ecosistema LangChain/LangGraph; la evaluación de trayectorias de agentes es la más madura; las librerías de scorers son abiertas (MIT).
   - *Desventajas*: el plan gratuito existe solo en la nube (los datos de incidentes saldrían del entorno local); el autohospedaje es un complemento *Enterprise* pago que exige licencia comercial y Kubernetes/Helm; obliga a crear cuentas externas.
3. **Opción C — Arize Phoenix**:
   - *Ventajas*: un contenedor liviano (SQLite o PostgreSQL); trazabilidad estándar sobre OpenTelemetry/OpenInference; datasets y experimentos en UI web.
   - *Desventajas*: Elastic License 2.0 (*source-available*, no OSI); funcionalidad repartida en varios paquetes (`phoenix-client`, `phoenix-evals`, `openinference-*`), lo que suma piezas que mantener alineadas.
4. **Opción D — Langfuse autohospedado**:
   - *Ventajas*: núcleo de código abierto MIT; interfaz muy completa (datasets, experimentos, gestión de prompts, LLM-as-a-Judge), similar a LangSmith.
   - *Desventajas*: su Compose despliega 6–7 contenedores (web, worker, PostgreSQL, ClickHouse, Redis, MinIO) con alto consumo de RAM, desproporcionado para un portátil que ya corre `db` y `api`; algunas funciones son empresariales pagas.

---

## 3. Decisión Arquitectónica

Se adopta la **Opción A — MLflow 3 autohospedado**. Es la única que cumple a la vez las tres restricciones duras: autohospedaje gratuito sin cuentas (descarta B), licencia plenamente abierta (pesa contra C) y huella de un solo contenedor (descarta D en un entorno local). Además ofrece de forma nativa las dos familias de *graders* que necesitamos, deterministas y LLM-as-a-Judge con Gemini, sin librerías puente.

Reglas estructurales que acompañan la decisión:
- **Aislamiento de código**: toda la evaluación vive en `evals/` (datasets, scorers, runners), fuera del núcleo hexagonal. `evals/` consume `src/` como lo haría cualquier adaptador, nunca al revés. Ruff (`TID251`) prohíbe `mlflow` en `src/domain/`, `src/application/` y `src/adapters/inbound/`.
- **Aislamiento de datos**: las evaluaciones usan una base PostgreSQL + pgvector dedicada (`db-eval`, base `*_eval`) que se vacía y se siembra en cada corrida; la base operativa nunca se toca.
- **Aislamiento de runtime**: `db-eval` y `mlflow` solo existen bajo el perfil `eval`; `docker compose up` sigue levantando únicamente la aplicación.
- **Juez parametrizado**: el modelo juez se configura aparte del modelo del agente, para reducir el sesgo de auto-preferencia.

```mermaid
flowchart LR
    subgraph Prod["Perfil por defecto"]
        API["api"]
        DB[("db — base operativa")]
        API --> DB
    end
    subgraph Hex["src/ (núcleo hexagonal)"]
        DOM["domain"]
        APP["application"]
        IN["adapters/inbound"]
        OUT["adapters/outbound (agentes, pgvector)"]
    end
    subgraph Evals["evals/ (fuera del núcleo)"]
        DS["datasets"]
        SC["scorers + juez"]
        RUN["runners"]
    end
    subgraph EvalProfile["Perfil eval"]
        DBE[("db-eval — base *_eval")]
        MLF["mlflow (UI + tracking)"]
    end
    LLM["Gemini (agente y juez)"]
    RUN --> OUT
    RUN --> APP
    RUN --> SC
    SC --> LLM
    OUT --> LLM
    RUN --> DBE
    RUN --> MLF
    IN --> APP
    APP --> DOM
    OUT --> APP
```

Las flechas indican dependencia: `evals/` depende de `src/` y de los contenedores del perfil `eval`; nada de `src/` ni de la base operativa depende de `evals/`.

---

## 4. Consecuencias y Trade-offs

- **Positivas**: las comparaciones baseline vs. agente quedan registradas y son reproducibles (mismo corpus sembrado, mismo golden dataset); se detectan regresiones de calidad y de costo (por ejemplo, llamadas al LLM que el cortocircuito debía ahorrar) que las pruebas unitarias no ven; el núcleo hexagonal no gana ninguna dependencia; la base operativa queda protegida por aislamiento físico más una guarda en código.
- **Negativas / Trade-offs**: dependencia pesada en el entorno de desarrollo y APIs GenAI de MLflow todavía en evolución, que exigen compensaciones locales; cada corrida completa consume cuota de Gemini (agente, embeddings y juez) y, en nivel gratuito, debe limitarse su paralelismo; los resultados del agente y del juez no son deterministas, por lo que se comparan corridas y no valores aislados; el juez LLM puede equivocarse, lo que obliga a auditarlo periódicamente contra juicio humano.

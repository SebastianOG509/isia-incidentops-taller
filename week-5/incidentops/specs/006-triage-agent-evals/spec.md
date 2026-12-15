# Feature Specification: Evaluación del Agente de Triaje frente al Motor de Reglas

**Feature Branch**: `006-triage-agent-evals`

**Created**: 2026-12-10

**Status**: Clarified

**Input**: User description: "Queremos evaluar cuantitativamente el desempeño del Agente de Triaje (`LangGraphTriageAgent`) frente al motor determinista por reglas (`RuleBasedTriageClassifier`) sobre los incidentes representativos del sistema, midiendo exactitud de severidad, exactitud de equipo, cumplimiento del contrato/estrategia y calidad de la justificación técnica con un juez LLM en nuestro servidor local de MLflow." (Plataforma decidida en ADR-006.)

## Clarifications

### Session 2026-12-10

- Q: ¿Qué casos forman la referencia? → A: Diez casos etiquetados (`TRIAGE-01`…`TRIAGE-10`) basados en INC-1001…INC-1010 de la Semana 1, en los casos 2, 4 y 5 del Taller de la Semana 3 y en un caso nuevo de borde (Ingress de Kubernetes); deben cubrir P0–P3 y los cuatro equipos.
- Q: ¿Qué equipo es la referencia de `TRIAGE-03` (reportes lentos con más de 10 000 órdenes)? → A: `Data-DBA`, coherente con el consenso de la Semana 1 y con el dominio (consulta pesada sobre grandes volúmenes); difiere de la guía (`Backend-Core`) y se documenta.
- Q: ¿Qué mide cada evaluador? → A: Exactitud de severidad; exactitud de equipo; contrato y estrategia (severidad y equipo dentro de los valores del dominio **y** estrategia igual a `langgraph_agent`, por lo que la línea base y cualquier respaldo silencioso puntúan "no"); y un juez LLM sobre la justificación.
- Q: ¿El juez penaliza una justificación bien argumentada cuya clasificación no coincide con la referencia? → A: No. El juez evalúa solo la calidad: anclaje en el reporte (y en los incidentes similares recuperados), ausencia de datos inventados y coherencia con la severidad y el equipo **que el sistema decidió**. La exactitud la miden los evaluadores deterministas; mezclarla contaría dos veces el mismo error.
- Q: ¿Qué modelo actúa como juez? → A: El configurado en `GEMINI_JUDGE_MODEL`, distinto del modelo del agente y razonando antes de decidir; por defecto `gemini-3.5-flash`: el `gemini-2.5-flash` sugerido ya no está disponible para cuentas nuevas y `gemini-3.8-flash` (primera elección) tiene un tope gratuito de 20 peticiones/día, insuficiente para la suite.
- Q: ¿Cómo se ejecuta la comparación? → A: Dos corridas nombradas en el experimento `incidentops-triage-evals` (`triage_rules_baseline` y `triage_langgraph_agent`) sobre la base aislada de evaluación, sin modificar el código de producción; con opción de omitir el juez para corridas rápidas.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Referencia confiable (Priority: P1)

El equipo de plataforma necesita un conjunto de casos etiquetados que represente bien el sistema.

**Why this priority**: sin una referencia válida, ninguna métrica tiene sentido.

**Independent Test**: validar la estructura y la cobertura del conjunto sin ejecutar ningún modelo.

**Acceptance Scenarios**:

1. **Escenario 1 — Golden dataset estructuralmente válido**: **Given** el conjunto de referencia de triaje,
   **When** se valida, **Then** contiene exactamente 10 casos únicos con entradas (`incident_id`, `raw_text`) y
   expectativas (`severity`, `recommended_team`, `expected_agent_strategy`), cubre las cuatro severidades
   P0–P3 y los cuatro equipos, y todos sus valores pertenecen al dominio.

---

### User Story 2 - Medir exactitud de forma determinista (Priority: P1)

El equipo quiere saber, caso por caso, si la severidad y el equipo asignados son correctos y si la respuesta
respeta el contrato del dominio y la estrategia esperada.

**Why this priority**: son las métricas objetivas que comparan agente y reglas.

**Independent Test**: aplicar los evaluadores a salidas conocidas, sin red.

**Acceptance Scenarios**:

1. **Escenario 2 — Exactitud de severidad y de equipo**: **Given** una salida `P0`/`Backend-Core` y una
   referencia `P0`/`Backend-Core`, **When** se evalúa, **Then** ambos evaluadores responden "yes"; **And Given**
   una salida `P2`/`Security-IAM` frente a la misma referencia, **Then** ambos responden "no" e indican el valor
   obtenido y el esperado.
2. **Escenario 3 — Contrato del dominio y estrategia**: **Given** una salida del agente con valores válidos y
   `strategy="langgraph_agent"`, **When** se evalúa el contrato, **Then** responde "yes"; **And Given** una
   severidad `P9`, un equipo inexistente, una salida de la línea base (`heuristic_baseline`) o una degradación
   silenciosa a `heuristic_fallback`, **Then** responde "no" indicando la causa.

---

### User Story 3 - Juzgar la calidad de la justificación (Priority: P2)

El equipo quiere saber si las justificaciones son útiles para un operador, más allá de acertar la etiqueta.

**Why this priority**: complementa la exactitud, pero depende de un modelo externo.

**Independent Test**: construir el juez sin llamar a la red.

**Acceptance Scenarios**:

1. **Escenario 4 — Juez configurable y offline al construirse**: **Given** `GEMINI_JUDGE_MODEL=gemini-3.5-flash`
   (o un modelo pasado explícitamente), **When** se construye el juez `triage_rationale_quality`, **Then** apunta a
   `gemini:/<modelo>`, responde solo "yes" o "no", razona antes de decidir y no realiza ninguna llamada de red.

---

### User Story 4 - Comparación registrada (Priority: P1)

El equipo quiere ver lado a lado la línea base y el agente en el servidor local de MLflow.

**Why this priority**: es el entregable que responde la pregunta de negocio.

**Independent Test**: ejecutar las dos corridas sobre la base aislada y revisar las métricas.

**Acceptance Scenarios**:

1. **Escenario 5 — Dos corridas comparables**: **Given** la base de evaluación sembrada con el corpus canónico y
   MLflow disponible, **When** se ejecuta la evaluación de triaje, **Then** el experimento `incidentops-triage-evals`
   registra las corridas `triage_rules_baseline` y `triage_langgraph_agent` sobre los mismos 10 casos con las
   cuatro métricas (`severity_exact_match`, `team_exact_match`, `domain_contract_and_strategy`,
   `triage_rationale_quality`), sin escribir en la base operativa ni modificar el código de producción.

### Edge Cases

- Juez no disponible (cuota, modelo retirado, tiempo agotado) → esa evaluación queda con error y no cuenta en la
  media; la corrida no se aborta y el error se reporta.
- Salida del agente degradada a respaldo → la exactitud puede ser correcta, pero el contrato/estrategia marca "no".
- Variabilidad del modelo → se comparan corridas registradas, no valores aislados.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El conjunto de referencia MUST tener 10 casos que cubran P0–P3 y los cuatro equipos.
- **FR-002**: MUST existir evaluadores deterministas de exactitud de severidad, de exactitud de equipo y de contrato/estrategia.
- **FR-003**: MUST existir un juez LLM de calidad de justificación, configurable por `GEMINI_JUDGE_MODEL`.
- **FR-004**: La evaluación MUST registrar dos corridas nombradas en `incidentops-triage-evals` sobre la base aislada.
- **FR-005**: La evaluación MUST poder ejecutarse sin el juez.
- **FR-006**: El código de producción (`src/`) MUST NOT modificarse; las pruebas de la suite MUST ser 100 % offline.

### Key Entities

- **Caso de referencia**: identificador, reporte, severidad y equipo esperados, estrategia esperada y notas.
- **Corrida de evaluación**: clasificador evaluado, modelos usados y métricas agregadas por evaluador.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Ambas corridas quedan registradas con las cuatro métricas sobre los mismos 10 casos.
- **SC-002**: La diferencia entre línea base y agente es visible por caso (qué casos acierta cada uno).
- **SC-003**: El 100 % de las pruebas de la suite pasa sin red, Docker ni servidor MLflow.

## Assumptions

- La base de evaluación y su corpus son los de la Práctica de la Semana 4 (`evals/seed_corpus.py`).
- La calibración humana del juez se hace sobre las 10 justificaciones de la corrida del agente (Reto 3).

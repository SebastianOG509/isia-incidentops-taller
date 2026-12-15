# Feature Specification: Triaje Agéntico con Respaldo Determinista

**Feature Branch**: `005-langgraph-triage-agent`

**Created**: 2026-12-01

**Status**: Clarified

**Input**: User description: "Cuando llegue un reporte de incidente (ya sea para triaje directo o para registro completo), queremos que el sistema entienda el problema real incluso si no usa palabras clave literales, consulte incidentes pasados parecidos como referencia de contexto y nunca deje de responder aunque falle el servicio de IA." (Decisión arquitectónica previa: ADR-005.)

## Clarifications

### Session 2026-12-01

- Q: ¿Qué campos nuevos expone el triaje? → A: `strategy` (`"langgraph_agent"` o `"heuristic_fallback"`; `"heuristic"` cuando no hay clasificador configurado) y `similar_incident_ids` (lista, máximo 3). En el registro se exponen como `triage_strategy` y `similar_incident_ids`. Los contratos previos no cambian (solo se añaden campos).
- Q: ¿Cómo se consulta el historial? → A: Antes de clasificar, un paso dedicado busca en todos los incidentes registrados (abiertos y resueltos), máximo 3, similitud ≥ 0,45. Si la búsqueda está vacía o falla, se clasifica igual con el texto.
- Q: ¿Cuándo se usa el respaldo? → A: Si falta `GEMINI_API_KEY`, el proveedor falla o agota el tiempo, o la salida trae severidad, equipo o componente fuera de los valores válidos: se usa el motor determinista con `strategy="heuristic_fallback"`. Sin clave configurada, la respuesta es siempre `heuristic_fallback`.
- Q: ¿Qué libertad tiene el agente para la clave de correlación? → A: Formato `componente:sintoma-en-kebab-case`, con prefijo igual al componente elegido; si un incidente similar describe la misma falla, el agente reutiliza su clave. Una clave fuera de formato se trata como salida inválida (respaldo).
- Q: ¿Qué componentes puede asignar el agente? → A: Solo los seis conocidos: `payments-gateway`, `auth-identity`, `database-cluster`, `reporting-api`, `frontend-ui`, `infra-certificates`. Otro valor es salida inválida (respaldo).
- Q: ¿Se informan los incidentes de referencia si el modelo falla tras recuperar historial? → A: Sí: el respaldo conserva los `similar_incident_ids` recuperados (vacíos si la recuperación falló).
- Q: ¿Se validan las entradas antes del agente? → A: Sí: identificador o texto vacíos → `422` en web, código `1` en terminal y error controlado en MCP, sin invocar al agente ni al almacenamiento.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Entender reportes parafraseados (Priority: P1)

Soporte recibe reportes escritos por clientes con sus propias palabras; el sistema debe asignar la
severidad, el componente y el equipo correctos aunque el reporte no use el vocabulario técnico esperado.

**Why this priority**: es la falla que motiva el hito (paráfrasis clasificadas como "sin clasificar").

**Independent Test**: clasificar un reporte de caída de cobros que no menciona "502" ni "urgente".

**Acceptance Scenarios**:

1. **Escenario 1 — Triaje agéntico de reporte parafraseado**: **Given** el reporte "Los usuarios no logran
   finalizar compras con tarjeta en el checkout de la tienda web; toda la facturación está caída desde hace
   15 minutos" (sin "502" ni "urgente") y el servicio de IA disponible, **When** soporte solicita su triaje,
   **Then** se clasifica como `P0`, `payments-gateway`, `Backend-Core` con `strategy="langgraph_agent"`.

---

### User Story 2 - Usar el historial como referencia (Priority: P2)

Al clasificar, el sistema consulta incidentes pasados parecidos y los informa, para que la clasificación
sea consistente con el historial y el operador sepa en qué se basó.

**Why this priority**: mejora consistencia y auditabilidad, pero la clasificación funciona sin historial.

**Independent Test**: con incidentes similares registrados, verificar que la respuesta los referencia.

**Acceptance Scenarios**:

1. **Escenario 2 — Enriquecimiento con historial**: **Given** registrados una caída de la pasarela de pagos
   (`INC-H1`, ya resuelta) y una falla de checkout (`INC-H2`), y una cuenta bloqueada no relacionada,
   **When** llega "Sigue fallando el cobro en carrito para clientes retail, mismo síntoma en checkout",
   **Then** `similar_incident_ids` contiene `INC-H1` e `INC-H2` (máximo 3, incluidos los resueltos) y la
   clasificación es coherente con ellos (`payments-gateway`, reutilizando su clave de correlación).

---

### User Story 3 - Nunca dejar de responder (Priority: P1)

Si el servicio de IA falla, no está configurado o responde algo inválido, el sistema sigue clasificando con
el motor determinista e indica que usó el respaldo.

**Why this priority**: el triaje es crítico; una caída del proveedor no puede detener la operación.

**Independent Test**: clasificar sin credenciales o con el proveedor fallando.

**Acceptance Scenarios**:

1. **Escenario 3 — Respaldo automático**: **Given** que el modelo falla, agota el tiempo, devuelve una
   severidad o componente inválido, o no hay `GEMINI_API_KEY`, **When** se solicita el triaje de una caída
   de pagos con HTTP 502, **Then** la respuesta es válida, la produce el motor determinista (`P0`,
   `payments-gateway:http-502`) y declara `strategy="heuristic_fallback"`.
2. **Escenario 4 — Rechazo de entradas vacías**: **Given** un identificador o texto vacío o solo con
   espacios, **When** se solicita el triaje o el registro, **Then** se rechaza (`422` / código `1` / error
   MCP) sin invocar al agente ni al almacenamiento.

---

### User Story 4 - Mismo comportamiento en todos los canales (Priority: P2)

Web, terminal y asistentes de IA (MCP) obtienen la misma clasificación enriquecida, tanto en el triaje
directo como en el registro de incidentes.

**Why this priority**: paridad entre adaptadores (Constitución, principio III).

**Independent Test**: comparar la respuesta de los tres canales para el mismo reporte.

**Acceptance Scenarios**:

1. **Escenario 5 — Paridad multi-adaptador**: **Given** el mismo reporte parafraseado del Escenario 1,
   **When** se clasifica por `POST /api/v1/incidents/triage`, el comando `triage` y la herramienta MCP
   `triage_incident`, y se registra con la herramienta MCP `create_incident`, **Then** los cuatro devuelven
   la misma clasificación, con `strategy`/`triage_strategy` y `similar_incident_ids`.

### Edge Cases

- Entradas vacías o solo espacios → rechazo antes del agente.
- Historial vacío o índice caído → el agente clasifica solo con el texto (`similar_incident_ids=[]`).
- Severidad, equipo o componente fuera de los valores válidos → respaldo.
- Clave de correlación fuera de formato o con prefijo distinto al componente → respaldo.
- Fallo del modelo tras recuperar historial → respaldo que conserva los IDs recuperados.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El triaje MUST clasificar severidad, componente, equipo y clave de correlación entendiendo el
  significado del reporte, no solo palabras clave.
- **FR-002**: Antes de clasificar, el sistema MUST consultar incidentes registrados similares como contexto.
- **FR-003**: Ante cualquier fallo del servicio de IA, el triaje MUST responder con el motor determinista.
- **FR-004**: Toda respuesta de triaje MUST indicar la estrategia usada y los incidentes de referencia.
- **FR-005**: El triaje directo y el registro de incidentes MUST usar el mismo clasificador.
- **FR-006**: Las entradas vacías MUST rechazarse antes de invocar al agente o al almacenamiento.
- **FR-007**: Los contratos existentes (Semana 2 y Práctica de la Semana 3) MUST seguir funcionando.
- **FR-008**: La clave de correlación MUST cumplir `componente:sintoma-kebab` con prefijo igual al componente.
- **FR-009**: El componente MUST ser uno de los seis conocidos; severidad y equipo, valores válidos del dominio.
- **FR-010**: La consulta de historial MUST incluir resueltos, máximo 3 resultados, similitud ≥ 0,45.

### Key Entities

- **Resultado de triaje**: severidad, componente, equipo, clave de correlación, justificación, estrategia
  usada e incidentes de referencia.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Los reportes parafraseados de referencia (caída de cobros, fuga entre empresas) se clasifican
  con la severidad correcta, frente a "sin clasificar" del motor de reglas.
- **SC-002**: El 100 % de los triajes responde aunque el servicio de IA no esté disponible.
- **SC-003**: El 100 % de las pruebas existentes sigue pasando sin red ni contenedores.

## Assumptions

- El historial disponible es el índice semántico de la Práctica (incidentes registrados); sin índice el
  agente clasifica solo con el texto.
- Las reglas de SLA no cambian: dependen de la severidad que entregue el clasificador.

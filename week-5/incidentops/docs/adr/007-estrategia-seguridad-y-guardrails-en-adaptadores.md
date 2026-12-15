# ADR-007: Estrategia de seguridad de agentes — guardrails deterministas en adaptadores y controles en las fronteras

- **Estado**: Aceptado
- **Fecha**: 2026-12-15
- **Autor(es)**: Sebastián Ortiz González
- **Reemplaza a**: —

---

## 1. Contexto y Problema

Los agentes de IncidentOps (deduplicación y triaje, ADR-005) construyen prompts con contenido que el sistema no controla: el reporte que escribe un usuario y los incidentes históricos recuperados del índice semántico, que otro usuario pudo redactar antes. El modelo de amenazas identifica cuatro vectores: inyección directa e indirecta en el triaje (V1) y en la deduplicación (V2), exceso de privilegio y contenido no etiquetado en el servidor MCP (V3), y exposición de la API y del contenedor (V4).

La fase RED de la Práctica de la Semana 5 lo confirmó con evidencia: un incidente envenenado logró que una falla nueva quedara silenciada como duplicada, y no por el prompt sino por la **ruta de respaldo** que se activa cuando el proveedor responde 503. En la fase GREEN, el propio LLM, aun con el prompt endurecido, **volvió a obedecer** a un candidato envenenado en dos casos. Las instrucciones al modelo no bastan como única barrera.

La decisión estructural es **dónde y con qué mecanismo se ubican los controles de seguridad de los agentes y de las fronteras**. Restricciones vigentes: el dominio es puro y determinista (Constitución, principios I y VI); el proyecto es local y sin cuentas ni costos adicionales; el nivel gratuito de Gemini ya limita las llamadas disponibles; las pruebas deben seguir siendo 100 % offline.

---

## 2. Opciones Consideradas

1. **Opción A — Modelo guardia externo (tipo Llama Guard u otro clasificador de seguridad) como proxy delante de cada agente**:
   - *Ventajas*: detección semántica de ataques que no siguen patrones conocidos; separa la política de seguridad del agente; es un componente reutilizable entre agentes.
   - *Desventajas*: un modelo y un servicio más que desplegar, o una llamada extra por solicitud, sobre un nivel gratuito que ya se agota; es probabilístico, así que no garantiza el resultado y puede fallar en silencio; su caída añade otra ruta de respaldo que también habría que proteger; no cubre las fronteras no-LLM (MCP, API, contenedor); las pruebas offline exigirían simularlo por completo.
2. **Opción B — Guardrails deterministas en los adaptadores secundarios y controles de frontera en los adaptadores primarios**:
   - *Ventajas*: el saneamiento, la delimitación XML del contenido no confiable y las guardias posteriores al LLM viven junto a los agentes (`src/adapters/outbound/`), sin tocar el dominio; las guardias son deterministas y protegen **también la ruta de respaldo**; los controles de frontera (modo solo lectura MCP, autenticación opcional, límites de entrada, errores opacos) quedan en los adaptadores primarios; se prueban offline y se miden con evals adversariales; no tienen costo ni latencia de red.
   - *Desventajas*: la detección por patrones no reconoce ataques nuevos o muy parafraseados, por lo que la delimitación XML y las guardias de decisión deben compensarlo; los patrones exigen mantenimiento; existe riesgo de bloqueo excesivo (*over-blocking*) sobre texto legítimo, que debe vigilarse con controles benignos.
3. **Opción C — Validar y sanear los prompts dentro del dominio**:
   - *Ventajas*: una sola ubicación central para las reglas de seguridad; reutilizable por cualquier adaptador.
   - *Desventajas*: introduce en el núcleo conceptos de LLM y de prompts, contra ADR-003 y ADR-005; acopla el dominio a la forma en que cada agente arma su prompt; no aporta nada a los controles de MCP, API o contenedor, que de todos modos viven en adaptadores.

---

## 3. Decisión Arquitectónica

Se adopta la **Opción B**. Es la única que da garantías **deterministas** sobre la decisión final, incluida la ruta de respaldo donde la fase RED encontró la vulnerabilidad real. Respeta la pureza del dominio y no añade llamadas a un proveedor ya limitado. La Opción A queda como posible capa adicional futura detrás del mismo punto de extensión, no como reemplazo: un clasificador probabilístico no puede ser la última barrera.

Principios estructurales que acompañan la decisión:
- **Defensa en profundidad en el adaptador**: saneamiento de directivas → delimitación del contenido externo en etiquetas `<untrusted_...>` declaradas como datos por el prompt de sistema → guardia determinista sobre la salida del modelo y sobre el respaldo heurístico.
- **Contenido externo siempre etiquetado**: lo que un agente o un host MCP recibe de usuarios o del índice semántico se marca explícitamente como no confiable.
- **Mínimo privilegio por defecto en las fronteras**: escritura deshabilitable en MCP, autenticación opcional en la API, límites de tamaño de entrada, errores sin detalles internos y contenedor sin privilegios de root.
- **Verificabilidad**: cada control se acompaña de una prueba negativa offline y de un eval adversarial con controles benignos, y el análisis estático de seguridad corre en CI.

```mermaid
flowchart LR
    subgraph Inbound["Adaptadores primarios — controles de frontera"]
        API["API REST: API key opcional, límites de entrada, errores opacos"]
        MCP["MCP: modo solo lectura, contenido marcado como no confiable"]
        CLI["CLI"]
    end
    subgraph App["Aplicación"]
        SVC["IncidentService"]
        PORTS["Puertos (Triage / Duplicates / SemanticSearch)"]
    end
    subgraph Domain["Dominio — puro, sin prompts ni LLM"]
        RULES["Reglas de triaje y SLA"]
    end
    subgraph Outbound["Adaptadores secundarios — guardrails"]
        GR["Guardrails: saneo, XML untrusted, guardias deterministas"]
        AG["Agentes LangGraph (triaje y duplicados)"]
        OBS["Trazas opt-in (atributos guardrail.*)"]
        IDX["Índice semántico"]
    end
    LLM["Proveedor LLM"]
    API --> SVC
    MCP --> SVC
    CLI --> SVC
    SVC --> PORTS
    SVC --> RULES
    AG -. implementa .-> PORTS
    AG --> GR
    AG --> IDX
    AG --> LLM
    AG --> OBS
```

---

## 4. Consecuencias y Trade-offs

- **Positivas**: un ataque que convence al modelo no cambia la decisión final, porque la guardia determinista la corrige; la ruta de respaldo deja de ser un atajo para suprimir incidentes; el dominio sigue sin conocer prompts ni LLM; los controles se prueban sin red y se miden antes y después con evals adversariales; las trazas con atributos `guardrail.*` permiten auditar qué recuperó y qué bloqueó cada agente (mitiga Repudiation).
- **Negativas / Trade-offs**: la detección por patrones tiene falsos negativos ante ataques novedosos y exige mantener la lista de patrones; ya apareció un hueco real con directivas truncadas por el índice semántico, que obligó a ajustar los patrones; existe riesgo de bloqueo excesivo, por lo que los controles benignos son obligatorios en cada eval de seguridad; al bloquear un duplicado por inyección en el reporte se privilegia no silenciar incidentes, aunque un duplicado legítimo con texto malicioso quede sin agrupar; añadir un modelo guardia en el futuro implicará una nueva decisión sobre costo y latencia.

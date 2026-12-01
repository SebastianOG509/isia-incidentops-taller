# ADR-005: Triaje agéntico con LangGraph detrás de un puerto, con el motor de reglas como respaldo determinista

- **Estado**: Aceptado
- **Fecha**: 2026-12-01
- **Autor(es)**: Sebastián Ortiz González
- **Reemplaza a**: `ADR-003` y la Constitución (principio I), **parcialmente**: se levanta la restricción de que el triaje sea *exclusivamente* el motor determinista de reglas del dominio. Ese motor deja de ser el único clasificador y pasa a ser la línea base y el respaldo automático detrás de un puerto; la pureza del dominio exigida por ADR-003 se mantiene intacta.

---

## 1. Contexto y Problema

El triaje de IncidentOps (severidad, componente, equipo y clave de correlación) es un motor de reglas por señales léxicas en el dominio. Funciona con reportes que usan el vocabulario esperado, pero falla con lo que más llega en producción:

- **Paráfrasis**: un reporte de caída total de cobros que no menciona "502" ni "pasarela" ("los usuarios no logran finalizar compras con tarjeta… toda la facturación está caída") cae en la regla genérica y sale como P2 de otro componente. Con eso también se rompe la detección de duplicados basada en la clave de correlación (caso INC-3102 de la Práctica).
- **Falsos negativos de seguridad**: una exposición de documentos de otras empresas al manipular un identificador (IDOR) no coincide con los términos de la regla de fuga entre clientes y queda como P2 sin clasificar, cuando debería ser P0.
- Cada corrección exige añadir términos a mano. El falso positivo por la palabra "hoy" se corrigió así en la Semana 1, y cada nueva formulación vuelve a abrir el mismo problema.

Al mismo tiempo, el triaje es una operación crítica que no puede dejar de responder. El modelo disponible es el nivel gratuito de Gemini, con cuotas, latencia variable y posibles cortes, y el sistema también se usa sin credenciales: pruebas, desarrollo local y CI.

La decisión estructural es **dónde vive un clasificador basado en LLM y cómo se relaciona con el motor determinista existente**.

---

## 2. Opciones Consideradas

1. **Opción A — Reemplazar el motor de reglas dentro de `src/domain/` por un clasificador LLM (acoplando `langchain-google-genai` al dominio)**:
   - *Ventajas*: un solo camino de clasificación, sin capa adicional; menos código de composición; el prompt y los criterios de severidad quedan junto a las entidades.
   - *Desventajas*: rompe la regla central de ADR-003 (dominio puro y determinista, sin SDKs externos); el dominio pasa a depender de red, credenciales y cuotas; las pruebas del dominio dejan de ser deterministas u obligan a simular el SDK dentro del núcleo; si el proveedor falla, el triaje deja de responder; cambiar de proveedor obliga a tocar el núcleo.
2. **Opción B — Puerto `TriageClassifierPort` en la capa de aplicación; el motor de reglas permanece en el dominio y se adapta como `RuleBasedTriageClassifier`; un `LangGraphTriageAgent` en `src/adapters/outbound/` implementa el puerto, reutiliza `IncidentSemanticSearchPort` para consultar incidentes similares y degrada al motor de reglas ante cualquier fallo**:
   - *Ventajas*: el dominio sigue puro y verificable con Ruff; el triaje nunca deja de responder porque el respaldo es determinista y local; el proveedor de LLM queda aislado en un adaptador intercambiable; las pruebas siguen siendo 100 % offline con dobles del puerto; REST, CLI y MCP obtienen el cambio sin modificarse, porque todos consumen `IncidentService`.
   - *Desventajas*: dos caminos de clasificación que pueden discrepar, así que la respuesta debe declarar qué estrategia la produjo; más piezas (grafo, validación de salida, composición en la fábrica); el comportamiento con LLM no es reproducible bit a bit y su calidad depende del prompt y del modelo; la recuperación de similares añade latencia y consumo de cuota.

---

## 3. Decisión Arquitectónica

Se adopta la **Opción B**. La necesidad de negocio que manda es "nunca dejar de responder aunque falle el servicio de IA", y solo puede garantizarse si el clasificador determinista sigue existiendo como respaldo local. La Opción A lo elimina y además invierte la dirección de dependencias que sostiene toda la arquitectura (ADR-003). Con la Opción B el agente es *una implementación más* de un puerto, igual que en ADR-004 PostgreSQL fue un adaptador más del repositorio.

Reglas estructurales que acompañan la decisión:
- **El dominio no conoce la IA**: el motor de reglas sigue siendo una función pura del dominio. Ningún SDK de LLM, LangGraph ni MCP entra en `src/domain/` ni en `src/application/`.
- **Respaldo obligatorio**: todo clasificador con IA debe degradar al motor determinista ante falta de credenciales, error, tiempo agotado o salida fuera de los valores válidos del dominio, y declarar la estrategia usada en su resultado.
- **Contexto por recuperación, no por documentos externos**: el agente usa como referencia el historial de incidentes registrados mediante el puerto de búsqueda semántica existente; no se incorporan *playbooks* ni *runbooks*.
- **Composición única**: la fábrica decide qué clasificador inyectar según la configuración. Ningún adaptador primario elige el clasificador.

```mermaid
flowchart LR
    subgraph Inbound["Adaptadores primarios"]
        API["REST"]
        CLI["CLI"]
        MCP["MCP"]
    end
    subgraph App["Aplicación"]
        SVC["IncidentService"]
        TCP["TriageClassifierPort"]
        SSP["IncidentSemanticSearchPort"]
    end
    subgraph Domain["Dominio (puro, determinista)"]
        RULES["Motor de reglas de triaje"]
    end
    subgraph Outbound["Adaptadores secundarios"]
        AGENT["LangGraphTriageAgent"]
        RB["RuleBasedTriageClassifier"]
        PGV["Índice semántico pgvector"]
        LLM["Proveedor LLM (Gemini)"]
    end
    API --> SVC
    CLI --> SVC
    MCP --> SVC
    SVC --> TCP
    AGENT -. implementa .-> TCP
    RB -. implementa .-> TCP
    AGENT --> SSP
    PGV -. implementa .-> SSP
    AGENT --> LLM
    AGENT -- respaldo --> RB
    RB --> RULES
```

---

## 4. Consecuencias y Trade-offs

- **Positivas**: el triaje entiende reportes parafraseados y casos de seguridad sin listas de palabras; la disponibilidad no depende del proveedor de IA; el dominio y su suite de pruebas siguen deterministas; el cambio llega a REST, CLI y MCP a la vez; el proveedor de LLM puede sustituirse implementando el mismo puerto.
- **Negativas / Trade-offs**: dos clasificadores pueden discrepar para el mismo texto, así que las respuestas exponen la estrategia y los incidentes de referencia para auditar; la calidad del agente depende del prompt y del modelo, y no puede probarse de forma determinista salvo con dobles; cada triaje con IA consume cuota y añade latencia (recuperación más inferencia); la clave de correlación propuesta por el agente puede diferir de la heurística, lo que cambia qué incidentes se agrupan como duplicados; aparece un costo operativo nuevo: credenciales, cuotas y monitoreo de la tasa de respaldo.

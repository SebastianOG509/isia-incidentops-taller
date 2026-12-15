# Roadmap de Producto — IncidentOps

| Hito | Nombre | Resultado de negocio esperado |
| :--- | :--- | :--- |
| **H001** | Triaje multi-interfaz | Clasificar y enrutar reportes de forma determinista, sin guardarlos, para consumo inmediato desde web y terminal. |
| **H002** | Resumen de incidentes activos | Consultar desde web y terminal los incidentes activos, cuántos incumplen su SLA y filtrar por componente. |
| **H003** | Ciclo de vida, duplicados y SLA | Registrar incidentes de forma persistente, alertar si ya existe otro equivalente abierto y auditar su SLA en cualquier instante. |
| **H004** | Persistencia relacional dedicada y runtime en contenedores | Ejecutar el servicio de forma reproducible en contenedores con una base de datos relacional dedicada y un chequeo real de conectividad. |
| **H005** | Triaje agéntico con respaldo determinista | Clasificar severidad, componente, equipo y clave de correlación con un agente que entienda reportes parafraseados y use incidentes similares como referencia, conservando el motor determinista como respaldo automático en todos los canales (web, terminal y MCP). |
| **H006** | Evaluación sistemática de agentes (*graders & evals*) | Disponer de una suite reproducible que compare cuantitativamente los clasificadores deterministas heredados frente a los agentes LangGraph en métricas exactas y en calidad de justificación (*LLM-as-a-Judge*), sobre una plataforma de evaluación autohospedada en contenedores. |
| **H007** | Endurecimiento de seguridad en adaptadores y *quality gates* | Defender los agentes y las fronteras del sistema frente a inyección de instrucciones, contenido envenenado, exceso de privilegios y exposición de la API y el contenedor (vectores V1–V4), sin comprometer la pureza del dominio, con compuertas automáticas de calidad y seguridad en cada cambio. |

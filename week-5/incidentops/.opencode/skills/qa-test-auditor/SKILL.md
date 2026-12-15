---
name: qa-test-auditor
description: Escribe y audita pruebas de IncidentOps con TDD guiado por contratos y detecta "pruebas engañosas" (reward hacking) generadas por IA: aserciones triviales, mocks que reemplazan la lógica bajo prueba, ausencia de casos límite y pruebas que seguirían pasando aunque se invierta la regla. Úsala al generar o revisar tests/, al subir cobertura con pytest-cov o cuando una suite "pasa demasiado fácil".
---

# QA Test Auditor (TDD por contratos + anti reward hacking)

## 1. Escribir primero desde el contrato (RED)
- Parte del contrato: escenario BDD del `spec.md`, docstring del puerto/caso de uso o regla del dominio
  (Constitución). Escribe el caso límite **antes** de tocar la implementación y confirma que falla por la razón correcta.
- Casos obligatorios por regla: camino feliz, borde exacto (p. ej. 08:00/18:00, 75 % del SLA, `>` estricto),
  entrada inválida (vacía, solo espacios, fuera de dominio) y error de dependencia (repositorio, LLM o índice caído).

## 2. Auditar la suite contra las 4 señales de prueba engañosa
Revisa cada prueba nueva y márcala si cae en alguna:
- **(a) Aserción vacía o trivial**: `assert res is not None`, `assert result`, comprobar solo el tipo o solo que no
  lanzó. Debe afirmarse el **valor de negocio** (severidad, minutos, IDs, código HTTP, mensaje).
- **(b) Mock que reemplaza la lógica bajo prueba**: dobles solo en las fronteras (LLM, índice semántico, red); nunca
  sustituir la función o el guardrail que se quiere verificar.
- **(c) Sin casos límite ni inválidos**: si solo hay caminos felices, la cobertura miente.
- **(d) Pasa aunque se invierta la regla**: aplica una **mutación mental o real** (desactivar la guardia, cambiar `>` por
  `>=`, invertir un `if`). Si la prueba sigue verde, no protege nada. En agentes, verifica además **por qué ruta** pasó
  (`strategy`, `rationale`, `candidate_ids`): un "no es duplicado" obtenido por cortocircuito no prueba la guardia.

## 3. Cobertura honesta
- Mide solo el núcleo de negocio: `uv run pytest --cov=src/domain --cov=src/application --cov-report=term-missing
  --cov-fail-under=80`.
- Cubre las líneas `Missing` con casos que afirmen comportamiento, no con llamadas sin aserciones. Si una línea solo
  se cubre con una prueba engañosa, déjala descubierta y repórtala.

## 4. Reporte
Para cada hallazgo: archivo de prueba, señal (a–d), por qué engaña y la corrección aplicada (aserción reforzada,
doble reubicado o caso límite añadido). Una suite queda aprobada cuando ruff y pytest pasan, la cobertura supera el
umbral sin pruebas infladas y las mutaciones de las reglas críticas hacen fallar al menos una prueba.

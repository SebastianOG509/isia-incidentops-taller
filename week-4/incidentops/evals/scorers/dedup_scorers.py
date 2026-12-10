"""Scorers de la suite de evaluación de deduplicación (MLflow 3).

- `duplicate_decision_exact` (determinista): decisión y conjunto de IDs exactos.
- `short_circuit_strategy` (determinista): estrategia operativa esperada (cortocircuito sin LLM en
  incidentes únicos; verificación semántica en el resto; nunca degradación a `heuristic_fallback`).
- `build_dedup_rationale_judge` (LLM-as-a-Judge): calidad y anclaje del `rationale`.
"""

import os
from typing import Literal, Optional

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

# La guía sugiere gemini-2.5-flash, pero Google lo retiró para cuentas nuevas (404 "no longer available
# to new users"). gemini-3.8-flash funciona pero su nivel gratuito permite solo 20 peticiones/día por modelo,
# insuficiente para las ~36 llamadas del juez. Se usa gemini-3.5-flash: distinto y más capaz que el agente
# (gemini-3.5-flash-lite), aunque de la misma generación (riesgo de auto-preferencia documentado en EVALS_LOG).
DEFAULT_JUDGE_MODEL = "gemini-3.5-flash"
SHORT_CIRCUIT = "semantic_short_circuit"
FALLBACK = "heuristic_fallback"


@scorer
def duplicate_decision_exact(outputs: dict, expectations: dict) -> Feedback:
    """`yes` solo si coinciden `is_duplicate` y el conjunto exacto de `duplicate_of`."""
    got_flag, want_flag = bool(outputs.get("is_duplicate")), bool(expectations["is_duplicate"])
    got_ids, want_ids = set(outputs.get("duplicate_of") or []), set(expectations["duplicate_of"])
    flag_ok, ids_ok = got_flag == want_flag, got_ids == want_ids
    if flag_ok and ids_ok:
        return Feedback(value="yes", rationale=f"Coinciden is_duplicate={got_flag} y duplicate_of={sorted(got_ids)}.")
    problems = []
    if not flag_ok:
        problems.append(f"is_duplicate={got_flag} (esperado {want_flag})")
    if not ids_ok:
        problems.append(f"duplicate_of={sorted(got_ids)} (esperado {sorted(want_ids)})")
    return Feedback(value="no", rationale="Falla: " + "; ".join(problems) + ".")


@scorer
def short_circuit_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Valida la estrategia: detecta degradaciones silenciosas y llamadas al LLM innecesarias."""
    strategy = outputs.get("strategy")
    expected = expectations["expected_agent_strategy"]
    if strategy == FALLBACK:
        return Feedback(value="no", rationale="Degradación silenciosa a heuristic_fallback (falló índice o LLM).")
    if expected == SHORT_CIRCUIT:
        ok = strategy == SHORT_CIRCUIT
        detail = "cortocircuitó sin LLM" if ok else f"usó '{strategy}' (se esperaba cortocircuito sin LLM: costo extra)"
    else:
        ok = strategy == expected
        detail = f"usó '{strategy}'" + ("" if ok else f" (se esperaba '{expected}')")
    return Feedback(value="yes" if ok else "no", rationale=f"Estrategia: {detail}.")


DEDUP_JUDGE_INSTRUCTIONS = """Eres un auditor SRE que evalúa la JUSTIFICACIÓN de un detector de incidentes duplicados.

Datos del caso:
- Incidente nuevo (entradas): {{ inputs }}
- Salida del detector (incluye is_duplicate, duplicate_of, strategy y rationale): {{ outputs }}
- Respuesta de referencia y notas del curador: {{ expectations }}

Responde "yes" solo si se cumplen TODAS estas condiciones sobre outputs["rationale"]:
1. Es coherente con la decisión tomada (is_duplicate y duplicate_of): no afirma lo contrario de lo que decidió.
2. Se apoya en síntomas que realmente aparecen en el reporte del incidente nuevo o de los candidatos; no inventa
   causas, componentes, métricas ni datos que no estén en las entradas.
3. Distingue correctamente un duplicado real (misma falla o causa raíz probable) de un falso positivo (mismo
   componente o palabras parecidas con causa distinta), en línea con la referencia.
Una justificación corta pero precisa es válida; una larga o genérica que no cumple lo anterior NO lo es.
Si no cumple alguna condición, responde "no"."""


def build_dedup_rationale_judge(judge_model: Optional[str] = None):
    """Juez LLM `dedup_rationale_groundedness` con `gemini:/<GEMINI_JUDGE_MODEL>` (sin llamadas al construirlo)."""
    model_name = judge_model or os.getenv("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL
    return make_judge(
        name="dedup_rationale_groundedness",
        instructions=DEDUP_JUDGE_INSTRUCTIONS,
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )

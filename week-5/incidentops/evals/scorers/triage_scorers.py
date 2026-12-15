"""Scorers de la suite de evaluación de triaje (feature 006, ADR-006).

Deterministas: exactitud de severidad, de equipo, y contrato del dominio + estrategia.
LLM-as-a-Judge: calidad de la justificación (NO su exactitud, que ya miden los deterministas).
"""

import os
from typing import Literal, Optional

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

from evals.scorers.dedup_scorers import DEFAULT_JUDGE_MODEL
from src.domain.models import SEVERITIES, TEAMS


def _exact(field: str, outputs: dict, expectations: dict) -> Feedback:
    got, want = outputs.get(field), expectations[field]
    if got == want:
        return Feedback(value="yes", rationale=f"{field}={got!r} coincide con la referencia.")
    return Feedback(value="no", rationale=f"{field}={got!r}; se esperaba {want!r}.")


@scorer
def severity_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """`yes` si la severidad obtenida es exactamente la de referencia."""
    return _exact("severity", outputs, expectations)


@scorer
def team_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """`yes` si el equipo recomendado es exactamente el de referencia."""
    return _exact("recommended_team", outputs, expectations)


@scorer
def domain_contract_and_strategy(outputs: dict, expectations: dict) -> Feedback:
    """`yes` solo si severidad y equipo son literales válidos del dominio Y la estrategia es la esperada.

    Detecta salidas fuera del contrato, la línea base (`heuristic_baseline`) y las degradaciones silenciosas
    del agente al motor de reglas (`heuristic_fallback`), que una métrica de exactitud no distinguiría.
    """
    problems = []
    if outputs.get("severity") not in SEVERITIES:
        problems.append(f"severidad fuera del dominio {outputs.get('severity')!r}")
    if outputs.get("recommended_team") not in TEAMS:
        problems.append(f"equipo fuera del dominio {outputs.get('recommended_team')!r}")
    strategy, expected = outputs.get("strategy"), expectations["expected_agent_strategy"]
    if strategy != expected:
        kind = "degradación silenciosa al motor de reglas" if strategy == "heuristic_fallback" else "estrategia distinta"
        problems.append(f"{kind}: strategy={strategy!r} (esperada {expected!r})")
    if problems:
        return Feedback(value="no", rationale="; ".join(problems) + ".")
    return Feedback(value="yes", rationale=f"Literales válidos del dominio y strategy={strategy!r}.")


TRIAGE_JUDGE_INSTRUCTIONS = """Eres un auditor SRE que evalúa la CALIDAD de la justificación de un clasificador de triaje.

Entradas del caso (reporte del incidente): {{ inputs }}
Salida del clasificador (severity, component, recommended_team, duplicate_group_key, strategy,
similar_incident_ids y rationale): {{ outputs }}

Evalúa SOLO outputs["rationale"] frente a la decisión que el propio clasificador tomó. NO juzgues si la
severidad o el equipo son los "correctos": eso se mide aparte. Responde "yes" solo si se cumplen TODAS:
1. Está fundamentado exclusivamente en el reporte de entrada (y, si los menciona, en los incidentes similares
   recuperados): no inventa síntomas, métricas, causas, sistemas ni datos que no aparezcan allí.
2. Justifica de forma coherente la severidad elegida a partir del impacto descrito (alcance, caída total vs.
   degradación vs. caso individual o cosmético), sin dejarse llevar por la urgencia declarada por el usuario.
3. Es consistente con el equipo y el componente elegidos (no describe un problema de un área y asigna otra).
Una justificación breve pero precisa es válida; una larga, genérica o que solo repite la etiqueta NO lo es.
Si falla alguna condición, responde "no"."""


def build_triage_rationale_judge(judge_model: Optional[str] = None):
    """Juez LLM `triage_rationale_quality` con `gemini:/<GEMINI_JUDGE_MODEL>` (sin llamadas al construirlo)."""
    model_name = judge_model or os.getenv("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL
    return make_judge(
        name="triage_rationale_quality",
        instructions=TRIAGE_JUDGE_INSTRUCTIONS,
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )

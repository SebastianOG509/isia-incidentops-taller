"""Utilidades compartidas por los runners de evaluación."""

from collections import defaultdict

import mlflow
from mlflow.entities import Feedback

VALUE_TO_SCORE = {"yes": 1.0, "no": 0.0, True: 1.0, False: 0.0}


def feedback_means(experiment_id: str, run_id: str) -> dict[str, float]:
    """Media por scorer/juez calculada desde las evaluaciones guardadas en las trazas de la corrida.

    MLflow 3.18 agrega en `result.metrics` los scorers `@scorer`, pero no siempre la media de los jueces
    `make_judge` (sus Feedback sí quedan en cada traza). Se recalcula aquí para registrarla de forma explícita.
    Las evaluaciones con error del juez no cuentan (no son ni yes ni no).
    """
    scores: dict[str, list[float]] = defaultdict(list)
    for trace in mlflow.search_traces(locations=[experiment_id], run_id=run_id, return_type="list"):
        for assessment in trace.info.assessments or []:
            if isinstance(assessment, Feedback) and assessment.value in VALUE_TO_SCORE:
                scores[assessment.name].append(VALUE_TO_SCORE[assessment.value])
    return {f"{name}/mean": sum(vals) / len(vals) for name, vals in scores.items() if vals}


def log_missing_means(experiment_id: str, run_id: str, reported: dict[str, float]) -> dict[str, float]:
    """Registra en la corrida las medias que MLflow no agregó y devuelve el conjunto completo."""
    complete = dict(reported)
    for name, value in feedback_means(experiment_id, run_id).items():
        if name not in complete:
            mlflow.log_metric(name, value, run_id=run_id)
            complete[name] = value
    return complete


FREE_TIER_DEFAULTS = {
    "MLFLOW_GENAI_EVAL_MAX_WORKERS": "1",          # un caso a la vez
    "MLFLOW_GENAI_EVAL_MAX_SCORER_WORKERS": "1",   # scorers en serie
    "MLFLOW_GENAI_EVAL_SCORER_RATE_LIMIT": "0.2",  # ≤ 1 invocación de juez cada 5 s (~12 RPM)
    "MLFLOW_GENAI_EVAL_MAX_RETRIES": "6",          # reintentos ante 429
}


def configure_free_tier_throttling() -> None:
    """Evita agotar la cuota por minuto del nivel gratuito de Gemini (configurable por entorno).

    Con los valores por defecto de MLflow (10 workers) el juez lanzaba ~16 llamadas casi simultáneas y
    Gemini respondía 429 "You exceeded your current quota" en parte de los casos.
    """
    import os

    for name, value in FREE_TIER_DEFAULTS.items():
        os.environ.setdefault(name, value)

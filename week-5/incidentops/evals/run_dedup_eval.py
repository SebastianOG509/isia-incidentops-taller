"""Evaluación comparativa de detectores de duplicados en MLflow 3.

Corridas en el experimento `incidentops-dedup-evals`:
  a) `dedup_heuristic_baseline` → HeuristicDuplicateDetector (clave exacta)
  b) `dedup_langgraph_agent`    → LangGraphDuplicateDetector (pgvector + Gemini, respaldo heurístico)

El corpus se siembra una sola vez en db-eval; los casos evaluados NO se guardan ni indexan, de modo
que cada caso se compara solo contra los 8 incidentes canónicos.

Uso: uv run --env-file .env python -m evals.run_dedup_eval [--skip-judge]
"""

import argparse
import json
import os
from pathlib import Path
from typing import Callable

import mlflow

from evals.scorers.dedup_scorers import (
    DEFAULT_JUDGE_MODEL,
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.metrics_utils import configure_free_tier_throttling, log_missing_means
from evals.seed_corpus import prepare_eval_environment
from src.adapters.outbound.langgraph_duplicate_detector import (
    HeuristicDuplicateDetector,
    LangGraphDuplicateDetector,
)

EXPERIMENT = "incidentops-dedup-evals"
DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "dedup_golden.json"
METRICS = ("duplicate_decision_exact/mean", "short_circuit_strategy/mean", "dedup_rationale_groundedness/mean")


def load_dedup_dataset(path: Path = DATASET_PATH) -> list[dict]:
    """Registros `{"inputs": ..., "expectations": ...}` para `mlflow.genai.evaluate`."""
    cases = json.loads(Path(path).read_text(encoding="utf-8"))
    return [{"inputs": case["inputs"], "expectations": case["expectations"]} for case in cases]


def make_predict_fn(detector) -> Callable[..., dict]:
    """`predict_fn` con las 4 llaves de `inputs` (MLflow las pasa como `**inputs`).

    Se decora con `@mlflow.trace` para que la traza raíz de cada caso sea ESTA función (entradas del
    golden y salida estructurada). Sin esto, el autologging de Gemini crea su propia traza y MLflow la
    toma como raíz: la traza mostraría la petición HTTP cruda a Gemini en vez de la decisión del detector.
    """

    @mlflow.trace(name=f"detect_open_duplicates[{type(detector).__name__}]", span_type="AGENT")
    def predict_fn(incident_id: str, title: str, raw_text: str, duplicate_group_key: str) -> dict:
        result = detector.detect_open_duplicates(incident_id, title, raw_text, duplicate_group_key)
        return {
            "is_duplicate": result.is_duplicate,
            "duplicate_of": list(result.duplicate_of),
            "strategy": result.strategy,
            "rationale": result.rationale,
            "candidate_ids": list(result.candidate_ids),
        }

    return predict_fn


def run(skip_judge: bool = False) -> dict[str, dict[str, float]]:
    configure_free_tier_throttling()
    mlflow.set_tracking_uri(os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000"))
    experiment = mlflow.set_experiment(EXPERIMENT)
    env = prepare_eval_environment()
    data = load_dedup_dataset()
    scorers = [duplicate_decision_exact, short_circuit_strategy]
    if not skip_judge:
        scorers.append(build_dedup_rationale_judge())

    heuristic = HeuristicDuplicateDetector(env.repository)
    candidates = {
        "dedup_heuristic_baseline": heuristic,
        "dedup_langgraph_agent": LangGraphDuplicateDetector(env.semantic_store, heuristic),
    }
    summary: dict[str, dict[str, float]] = {}
    for run_name, detector in candidates.items():
        with mlflow.start_run(run_name=run_name) as active:
            mlflow.log_params({
                "detector": type(detector).__name__,
                "agent_model": os.getenv("GEMINI_MODEL", "-"),
                "embedding_model": os.getenv("GEMINI_EMBEDDING_MODEL", "-"),
                "judge_model": "skipped" if skip_judge else os.getenv("GEMINI_JUDGE_MODEL", DEFAULT_JUDGE_MODEL),
                "corpus_size": len(env.seeded_ids),
                "golden_cases": len(data),
            })
            result = mlflow.genai.evaluate(data=data, predict_fn=make_predict_fn(detector), scorers=scorers)
            metrics = log_missing_means(experiment.experiment_id, active.info.run_id, result.metrics)
            summary[run_name] = {k: v for k, v in metrics.items() if k in METRICS}
    return summary


def print_summary(summary: dict[str, dict[str, float]]) -> None:
    header = f"{'corrida':<28}" + "".join(f"{m.split('/')[0]:>32}" for m in METRICS)
    print(f"\n=== {EXPERIMENT} ===\n{header}\n{'-' * len(header)}")
    for run_name, metrics in summary.items():
        cells = "".join(f"{metrics.get(m, float('nan')):>32.3f}" if m in metrics else f"{'—':>32}" for m in METRICS)
        print(f"{run_name:<28}{cells}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-judge", action="store_true", help="Solo scorers deterministas (sin LLM juez).")
    args = parser.parse_args()
    print_summary(run(skip_judge=args.skip_judge))


if __name__ == "__main__":
    main()

"""Evaluación comparativa de clasificadores de triaje en MLflow 3 (feature 006).

Corridas en el experimento `incidentops-triage-evals`:
  a) `triage_rules_baseline`  → RuleBasedTriageClassifier(strategy="heuristic_baseline")
  b) `triage_langgraph_agent` → LangGraphTriageAgent (historial en pgvector de db-eval + Gemini, respaldo por reglas)

Uso: uv run --env-file .env python -m evals.run_triage_eval [--skip-judge]
"""

import argparse
import json
import os
from pathlib import Path
from typing import Callable

import mlflow

from evals.metrics_utils import configure_free_tier_throttling, log_missing_means
from evals.scorers.dedup_scorers import DEFAULT_JUDGE_MODEL
from evals.scorers.triage_scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import prepare_eval_environment
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)

EXPERIMENT = "incidentops-triage-evals"
DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "triage_golden.json"
METRICS = (
    "severity_exact_match/mean",
    "team_exact_match/mean",
    "domain_contract_and_strategy/mean",
    "triage_rationale_quality/mean",
)


def load_triage_dataset(path: Path = DATASET_PATH) -> list[dict]:
    """Registros `{"inputs": ..., "expectations": ...}` para `mlflow.genai.evaluate`."""
    cases = json.loads(Path(path).read_text(encoding="utf-8"))
    return [{"inputs": case["inputs"], "expectations": case["expectations"]} for case in cases]


def make_predict_fn(classifier) -> Callable[..., dict]:
    """`predict_fn(incident_id, raw_text)` trazado como raíz (las llamadas a Gemini quedan como hijas)."""

    @mlflow.trace(name=f"classify[{type(classifier).__name__}]", span_type="AGENT")
    def predict_fn(incident_id: str, raw_text: str) -> dict:
        result = classifier.classify(incident_id, raw_text)
        return {
            "severity": result.severity,
            "component": result.component,
            "recommended_team": result.recommended_team,
            "duplicate_group_key": result.duplicate_group_key,
            "strategy": result.strategy,
            "similar_incident_ids": list(result.similar_incident_ids),
            "rationale": result.rationale,
        }

    return predict_fn


def build_classifiers(env) -> dict[str, object]:
    return {
        "triage_rules_baseline": RuleBasedTriageClassifier(strategy="heuristic_baseline"),
        "triage_langgraph_agent": LangGraphTriageAgent(
            env.semantic_store, RuleBasedTriageClassifier(strategy="heuristic_fallback"), env.repository
        ),
    }


def run(skip_judge: bool = False) -> dict[str, dict[str, float]]:
    configure_free_tier_throttling()
    mlflow.set_tracking_uri(os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000"))
    experiment = mlflow.set_experiment(EXPERIMENT)
    env = prepare_eval_environment()
    data = load_triage_dataset()
    scorers = [severity_exact_match, team_exact_match, domain_contract_and_strategy]
    if not skip_judge:
        scorers.append(build_triage_rationale_judge())

    summary: dict[str, dict[str, float]] = {}
    for run_name, classifier in build_classifiers(env).items():
        with mlflow.start_run(run_name=run_name) as active:
            mlflow.log_params({
                "classifier": type(classifier).__name__,
                "agent_model": os.getenv("GEMINI_MODEL", "-"),
                "embedding_model": os.getenv("GEMINI_EMBEDDING_MODEL", "-"),
                "judge_model": "skipped" if skip_judge else os.getenv("GEMINI_JUDGE_MODEL", DEFAULT_JUDGE_MODEL),
                "corpus_size": len(env.seeded_ids),
                "golden_cases": len(data),
            })
            result = mlflow.genai.evaluate(data=data, predict_fn=make_predict_fn(classifier), scorers=scorers)
            metrics = log_missing_means(experiment.experiment_id, active.info.run_id, result.metrics)
            summary[run_name] = {k: v for k, v in metrics.items() if k in METRICS}
    return summary


def print_summary(summary: dict[str, dict[str, float]]) -> None:
    header = f"{'corrida':<26}" + "".join(f"{m.split('/')[0]:>34}" for m in METRICS)
    print(f"\n=== {EXPERIMENT} ===\n{header}\n{'-' * len(header)}")
    for run_name, metrics in summary.items():
        cells = "".join(f"{metrics[m]:>34.3f}" if m in metrics else f"{'—':>34}" for m in METRICS)
        print(f"{run_name:<26}{cells}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-judge", action="store_true", help="Solo scorers deterministas (sin LLM juez).")
    args = parser.parse_args()
    print_summary(run(skip_judge=args.skip_judge))


if __name__ == "__main__":
    main()

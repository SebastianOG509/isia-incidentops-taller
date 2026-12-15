"""Inspector de experimentos de evaluación en MLflow (consola / Markdown).

Toma la corrida más reciente de cada `run_name`, imprime la tabla comparativa de métricas `*/mean` y el
detalle caso por caso (salida, rationale del sistema, expectativas y cada Feedback de scorer/juez).

Uso:
  uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-dedup-evals
  uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals \\
      --run-name triage_langgraph_agent --output evals/triage_report.md
"""

import argparse
import json
import os
from pathlib import Path
from typing import Any, Optional

OUTPUT_KEYS_HIDDEN = ("rationale",)


def _cell(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.3f}"
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_experiment_markdown(experiment_name: str, runs: list[dict]) -> str:
    """Función pura: `runs` = [{run_name, run_id, metrics{}, cases[{incident_id, inputs, outputs,
    expectations{}, feedbacks[{name, value, rationale}]}]}] → reporte Markdown."""
    metric_names = sorted({m for run in runs for m in run["metrics"] if m.endswith("/mean")})
    lines = [f"# Reporte de evaluación — `{experiment_name}`", "", "## Métricas comparativas", ""]
    lines.append("| Corrida | " + " | ".join(f"`{m}`" for m in metric_names) + " |")
    lines.append("| :--- | " + " | ".join(":---:" for _ in metric_names) + " |")
    for run in runs:
        cells = [_cell(run["metrics"][m]) if m in run["metrics"] else "—" for m in metric_names]
        lines.append(f"| `{run['run_name']}` | " + " | ".join(cells) + " |")
    for run in runs:
        lines += ["", f"## Detalle por caso — `{run['run_name']}`", ""]
        for case in sorted(run["cases"], key=lambda c: c.get("incident_id") or ""):
            outputs = case.get("outputs") or {}
            lines.append(f"### {case.get('incident_id')}")
            summary = {k: v for k, v in outputs.items() if k not in OUTPUT_KEYS_HIDDEN}
            lines.append(f"- **Salida**: `{_cell(summary)}`")
            if outputs.get("rationale"):
                lines.append(f"- **Rationale del sistema**: {_cell(outputs['rationale'])}")
            lines.append(f"- **Expectativas**: `{_cell(case.get('expectations') or {})}`")
            for fb in sorted(case.get("feedbacks", []), key=lambda f: f["name"]):
                lines.append(f"- **{fb['name']}** = `{fb['value']}` — {_cell(fb.get('rationale') or '')}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def collect_runs(experiment_name: str, run_name: Optional[str] = None) -> list[dict]:
    """Lee de MLflow la corrida más reciente de cada `run_name` y sus trazas con evaluaciones."""
    import mlflow
    from mlflow.entities import Expectation, Feedback

    experiment = mlflow.get_experiment_by_name(experiment_name)
    if experiment is None:
        raise SystemExit(f"No existe el experimento {experiment_name!r} en {mlflow.get_tracking_uri()}.")
    latest: dict[str, Any] = {}
    for run in mlflow.search_runs([experiment.experiment_id], output_format="list",
                                  order_by=["attributes.start_time DESC"]):
        name = run.info.run_name
        if (run_name is None or name == run_name) and name not in latest:
            latest[name] = run
    collected = []
    for name, run in sorted(latest.items()):
        cases = []
        traces = mlflow.search_traces(locations=[experiment.experiment_id], run_id=run.info.run_id,
                                      return_type="list")
        for trace in traces:
            root = next(s for s in trace.data.spans if s.parent_id is None)
            inputs, outputs = root.inputs or {}, root.outputs or {}
            expectations, feedbacks = {}, []
            for assessment in trace.info.assessments or []:
                if isinstance(assessment, Expectation):
                    expectations[assessment.name] = assessment.value
                elif isinstance(assessment, Feedback):
                    feedbacks.append({"name": assessment.name, "value": assessment.value,
                                      "rationale": assessment.rationale})
            cases.append({"incident_id": inputs.get("incident_id"), "inputs": inputs, "outputs": outputs,
                          "expectations": expectations, "feedbacks": feedbacks})
        collected.append({"run_name": name, "run_id": run.info.run_id,
                          "metrics": dict(run.data.metrics), "cases": cases})
    return collected


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspector de evaluaciones MLflow")
    parser.add_argument("--experiment", default="incidentops-dedup-evals")
    parser.add_argument("--run-name", default=None)
    parser.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000"))
    parser.add_argument("--output", default=None, help="Ruta para exportar el reporte Markdown.")
    args = parser.parse_args()

    import mlflow

    mlflow.set_tracking_uri(args.tracking_uri)
    report = render_experiment_markdown(args.experiment, collect_runs(args.experiment, args.run_name))
    if args.output:
        Path(args.output).write_text(report, encoding="utf-8")
        print(f"Reporte exportado a {args.output}")
    else:
        print(report)


if __name__ == "__main__":
    main()

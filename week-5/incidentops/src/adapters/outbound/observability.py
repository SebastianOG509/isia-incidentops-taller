"""Observabilidad opt-in de los agentes con MLflow 3 (Semana 5, mitigación de Repudiation).

Vive solo en `src/adapters/outbound/` (Ruff TID251 prohíbe `mlflow` en domain/application/inbound).
Con `MLFLOW_TRACING_ENABLED` apagado (valor por defecto) todas las funciones son no-op y ni
siquiera importan `mlflow`, de modo que pytest, la CLI y CI no cambian de comportamiento.
"""

import os
import sys
from typing import Any, Mapping, Optional

_TRUE_VALUES = {"1", "true", "yes", "on"}
_configured = False


def is_mlflow_tracing_enabled() -> bool:
    """Lee `MLFLOW_TRACING_ENABLED` (false por defecto)."""
    return os.getenv("MLFLOW_TRACING_ENABLED", "false").strip().lower() in _TRUE_VALUES


def configure_mlflow_tracing(
    tracking_uri: Optional[str] = None, experiment_name: Optional[str] = None
) -> bool:
    """Activa el autologging de LangChain/LangGraph en MLflow una sola vez.

    Devuelve True si el tracing quedó activo. Es idempotente y no lanza errores: un fallo de
    configuración se informa por stderr y el agente sigue funcionando sin trazas.
    """
    global _configured
    if not is_mlflow_tracing_enabled():
        return False
    try:
        import mlflow

        uri = tracking_uri or os.getenv("MLFLOW_TRACKING_URI")
        if uri:
            mlflow.set_tracking_uri(uri)
        if experiment_name:
            mlflow.set_experiment(experiment_name)
        if not _configured:
            mlflow.langchain.autolog(log_traces=True, silent=True)
            _configured = True
        return True
    except Exception as exc:  # observabilidad nunca debe romper el servicio
        print(f"[observability] no se pudo activar el tracing: {exc}", file=sys.stderr)
        return False


def _serializable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple, set)):
        return [_serializable(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): _serializable(v) for k, v in value.items()}
    return str(value)


def record_trace_attributes(attributes: Mapping[str, Any]) -> bool:
    """Adjunta atributos al span activo. Sin tracing o sin span activo no hace nada (devuelve False)."""
    if not is_mlflow_tracing_enabled():
        return False
    try:
        import mlflow

        span = mlflow.get_current_active_span()
        if span is None:
            return False
        span.set_attributes({key: _serializable(value) for key, value in attributes.items()})
        return True
    except Exception as exc:
        print(f"[observability] no se pudieron registrar atributos: {exc}", file=sys.stderr)
        return False

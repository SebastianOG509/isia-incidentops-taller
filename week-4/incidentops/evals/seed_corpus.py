"""Corpus semilla aislado para evaluaciones (Semana 4).

Siembra los 8 incidentes canónicos NO duplicados de `data/sample_incidents.json` en la base de
evaluación `db-eval` (`incidentops_eval`), con aislamiento físico de la base operativa `db`.
INC-1006 e INC-1008 quedan fuera: son las consultas de duplicación del golden dataset.

Uso: uv run --env-file .env python -m evals.seed_corpus
"""

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import psycopg

from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore
from src.domain.models import Incident
from src.domain.triage_rules import classify_incident_report

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = PROJECT_ROOT / "data" / "sample_incidents.json"

SEED_IDS: tuple[str, ...] = (
    "INC-1001", "INC-1002", "INC-1003", "INC-1004",
    "INC-1005", "INC-1007", "INC-1009", "INC-1010",
)
EXCLUDED_IDS: tuple[str, ...] = ("INC-1006", "INC-1008")

CANONICAL_TITLES: dict[str, str] = {
    "INC-1001": "HTTP 502 en el gateway de pagos con tarjeta",
    "INC-1002": "Cuenta de usuario bloqueada tras intentos fallidos",
    "INC-1003": "Dashboard de reportes históricos lento con >10k órdenes",
    "INC-1004": "Solicitud de cambiar color del botón exportar CSV",
    "INC-1005": "PostgreSQL primario con pool de conexiones saturado",
    "INC-1007": "Datos de otra organización visibles en el portal",
    "INC-1009": "Exportación de reportes lenta",
    "INC-1010": "Rotación programada de certificado TLS en staging",
}


@dataclass(frozen=True)
class SeedIncident:
    incident: Incident
    raw_text: str


@dataclass
class EvalEnvironment:
    dsn: str
    repository: Any
    semantic_store: Any
    seeded_ids: list[str]


def resolve_eval_database_url(env: Optional[dict] = None) -> str:
    """Lee `EVAL_DATABASE_URL` con guardas para no tocar NUNCA la base operativa."""
    env = os.environ if env is None else env
    url = (env.get("EVAL_DATABASE_URL") or "").strip()
    if not url:
        raise ValueError("EVAL_DATABASE_URL no está definida (debe apuntar a db-eval).")
    parsed = urlparse(url)
    if parsed.scheme not in ("postgresql", "postgres"):
        raise ValueError(f"EVAL_DATABASE_URL debe ser PostgreSQL; recibido esquema {parsed.scheme!r}.")
    database = parsed.path.lstrip("/")
    if not database.endswith("_eval"):
        raise ValueError(
            f"La base de evaluación debe terminar en '_eval' (recibido {database!r}); "
            "nunca se evalúa sobre la base operativa."
        )
    operational = (env.get("DATABASE_URL") or "").strip()
    if operational and operational.rstrip("/") == url.rstrip("/"):
        raise ValueError("EVAL_DATABASE_URL no puede coincidir con DATABASE_URL.")
    return url


def reset_eval_tables(eval_dsn: str) -> None:
    """Vacía `incident_embeddings` e `incidents` en db-eval (si existen) para corridas reproducibles."""
    resolve_eval_database_url({"EVAL_DATABASE_URL": eval_dsn})  # segunda barrera
    with psycopg.connect(eval_dsn, connect_timeout=5) as conn:
        for table in ("incident_embeddings", "incidents"):
            exists = conn.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()[0]
            if exists:
                conn.execute(f"TRUNCATE TABLE {table}")


def load_seed_corpus(sample_path: Path = SAMPLE_PATH) -> list[SeedIncident]:
    """Los 8 incidentes canónicos, clasificados con el motor determinista del dominio."""
    items = {item["id"]: item for item in json.loads(Path(sample_path).read_text(encoding="utf-8"))}
    corpus = []
    for incident_id in SEED_IDS:
        item = items[incident_id]
        triage = classify_incident_report(incident_id, item["raw_text"])
        corpus.append(SeedIncident(
            incident=Incident(
                incident_id=incident_id,
                title=CANONICAL_TITLES[incident_id],
                component=triage.component,
                severity=triage.severity,
                status="OPEN",
                created_at=datetime.fromisoformat(item["created_at"]),
                recommended_team=triage.recommended_team,
                duplicate_group_key=triage.duplicate_group_key,
            ),
            raw_text=item["raw_text"],
        ))
    return corpus


def seed_eval_corpus(repository, semantic_store=None, sample_path: Path = SAMPLE_PATH) -> list[str]:
    """Guarda (y opcionalmente indexa) el corpus. Inyectable con dobles en memoria."""
    seeded = []
    for seed in load_seed_corpus(sample_path):
        repository.save_incident(seed.incident)
        if semantic_store is not None:
            inc = seed.incident
            semantic_store.index_incident(inc.incident_id, inc.title, seed.raw_text, inc.component, inc.status)
        seeded.append(seed.incident.incident_id)
    return seeded


def prepare_eval_environment(embeddings=None) -> EvalEnvironment:
    """Valida la URL, limpia db-eval y siembra los 8 incidentes en el repositorio y en pgvector."""
    dsn = resolve_eval_database_url()
    reset_eval_tables(dsn)
    repository = create_repository(dsn)
    store = PgVectorIncidentSemanticStore(dsn=dsn, embeddings=embeddings)
    seeded = seed_eval_corpus(repository, store)
    return EvalEnvironment(dsn=dsn, repository=repository, semantic_store=store, seeded_ids=seeded)


def main() -> int:
    if not os.getenv("GEMINI_API_KEY", "").strip():
        print("ERROR: GEMINI_API_KEY no definida (se necesita para los embeddings).", file=sys.stderr)
        return 1
    try:
        env = prepare_eval_environment()
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    target = urlparse(env.dsn)
    print(f"db-eval: {target.hostname}:{target.port}/{target.path.lstrip('/')}")
    print(f"{len(env.seeded_ids)} incidentes sembrados e indexados: {', '.join(env.seeded_ids)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

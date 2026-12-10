"""Semana 4 (Práctica Guiada): suite de evaluación de deduplicación — pruebas 100 % offline.

Sin Gemini, sin Docker y sin servidor MLflow: corpus con dobles en memoria, scorers llamados
directamente y el juez solo se construye (nunca se invoca).
"""

import json
from collections import Counter

import pytest

from evals.inspect_eval import render_experiment_markdown
from evals.run_dedup_eval import DATASET_PATH, load_dedup_dataset, make_predict_fn
from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    EXCLUDED_IDS,
    load_seed_corpus,
    resolve_eval_database_url,
    seed_eval_corpus,
)
from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.langgraph_duplicate_detector import HeuristicDuplicateDetector
from tests.fakes import InMemorySemanticStore

EVAL_URL = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
APP_URL = "postgresql://incidentops:incidentops@localhost:5432/incidentops"


# --- Corpus semilla ---------------------------------------------------------------------
def test_load_seed_corpus_carga_8_incidentes_sin_los_duplicados_reservados():
    corpus = load_seed_corpus()
    ids = [seed.incident.incident_id for seed in corpus]

    assert len(ids) == 8
    assert not set(EXCLUDED_IDS) & set(ids)
    assert all(seed.incident.status == "OPEN" for seed in corpus)
    inc_1001 = next(s.incident for s in corpus if s.incident.incident_id == "INC-1001")
    assert inc_1001.duplicate_group_key == "payments-gateway:http-502"  # clave real del dominio


def test_seed_eval_corpus_con_repositorio_y_store_en_memoria():
    repository, store = create_repository("sqlite:///:memory:"), InMemorySemanticStore()

    seeded = seed_eval_corpus(repository, store)

    assert len(seeded) == 8 and set(store.rows) == set(seeded)
    assert repository.get_incident("INC-1005").severity == "P1"


# --- Guarda de la base de evaluación ------------------------------------------------------
def test_resolve_eval_database_url_acepta_db_eval():
    assert resolve_eval_database_url({"EVAL_DATABASE_URL": EVAL_URL, "DATABASE_URL": APP_URL}) == EVAL_URL


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"EVAL_DATABASE_URL": "   "},
        {"EVAL_DATABASE_URL": APP_URL},  # base operativa
        {"EVAL_DATABASE_URL": "sqlite:///./incidentops_eval.db"},
        {"EVAL_DATABASE_URL": EVAL_URL, "DATABASE_URL": EVAL_URL},  # misma que la operativa
    ],
    ids=["vacia", "espacios", "base-operativa", "no-postgres", "igual-a-database-url"],
)
def test_resolve_eval_database_url_rechaza_urls_peligrosas(env):
    with pytest.raises(ValueError):
        resolve_eval_database_url(env)


# --- Golden dataset -----------------------------------------------------------------------
def test_golden_dataset_tiene_8_casos_validos_y_balanceados():
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    assert len(raw) == 8
    assert Counter(case["category"] for case in raw) == {
        "duplicado_lexico": 2, "duplicado_parafraseado": 2,
        "trampa_falso_positivo": 2, "incidente_unico": 2,
    }
    for case in raw:
        assert set(case["inputs"]) == {"incident_id", "title", "raw_text", "duplicate_group_key"}
        assert set(case["expectations"]) == {"is_duplicate", "duplicate_of", "expected_agent_strategy", "notes"}
        assert case["expectations"]["is_duplicate"] == bool(case["expectations"]["duplicate_of"])
    assert [r["inputs"]["incident_id"] for r in load_dedup_dataset()] == [c["inputs"]["incident_id"] for c in raw]


def test_predict_fn_recibe_las_4_llaves_de_inputs():
    repository = create_repository("sqlite:///:memory:")
    seed_eval_corpus(repository)
    predict = make_predict_fn(HeuristicDuplicateDetector(repository))
    first = load_dedup_dataset()[0]

    output = predict(**first["inputs"])

    assert output["is_duplicate"] is True and output["duplicate_of"] == ["INC-1001"]
    assert {"is_duplicate", "duplicate_of", "strategy", "rationale", "candidate_ids"} == set(output)


# --- Scorers deterministas ----------------------------------------------------------------
DUP = {"is_duplicate": True, "duplicate_of": ["INC-1001"], "expected_agent_strategy": "langgraph_semantic_verified"}
UNIQUE = {"is_duplicate": False, "duplicate_of": [], "expected_agent_strategy": "semantic_short_circuit"}


def test_duplicate_decision_exact_yes_y_no():
    assert duplicate_decision_exact(outputs={"is_duplicate": True, "duplicate_of": ["INC-1001"]}, expectations=DUP).value == "yes"
    wrong_ids = duplicate_decision_exact(outputs={"is_duplicate": True, "duplicate_of": ["INC-1005"]}, expectations=DUP)
    missed = duplicate_decision_exact(outputs={"is_duplicate": False, "duplicate_of": []}, expectations=DUP)
    assert wrong_ids.value == missed.value == "no"
    assert "INC-1005" in wrong_ids.rationale


def test_short_circuit_strategy_yes_y_no():
    assert short_circuit_strategy(outputs={"strategy": "semantic_short_circuit"}, expectations=UNIQUE).value == "yes"
    assert short_circuit_strategy(outputs={"strategy": "langgraph_semantic_verified"}, expectations=DUP).value == "yes"
    paid_llm = short_circuit_strategy(outputs={"strategy": "langgraph_semantic_verified"}, expectations=UNIQUE)
    degraded = short_circuit_strategy(outputs={"strategy": "heuristic_fallback"}, expectations=DUP)
    baseline = short_circuit_strategy(outputs={"strategy": "heuristic"}, expectations=DUP)
    assert paid_llm.value == degraded.value == baseline.value == "no"
    assert "heuristic_fallback" in degraded.rationale


# --- Juez LLM (solo construcción) ---------------------------------------------------------
def test_build_dedup_rationale_judge_sin_red():
    judge = build_dedup_rationale_judge(judge_model="gemini-2.5-flash")
    assert judge.name == "dedup_rationale_groundedness"
    assert judge.model == "gemini:/gemini-2.5-flash"


def test_build_dedup_rationale_judge_lee_gemini_judge_model(monkeypatch):
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-3.8-flash")
    assert build_dedup_rationale_judge().model == "gemini:/gemini-3.8-flash"


# --- Inspector ----------------------------------------------------------------------------
def test_render_experiment_markdown_tabla_y_detalle():
    runs = [
        {"run_name": "dedup_heuristic_baseline", "run_id": "r1",
         "metrics": {"duplicate_decision_exact/mean": 0.875, "short_circuit_strategy/mean": 0.0},
         "cases": []},
        {"run_name": "dedup_langgraph_agent", "run_id": "r2",
         "metrics": {"duplicate_decision_exact/mean": 1.0, "short_circuit_strategy/mean": 0.75},
         "cases": [{"incident_id": "INC-4102", "inputs": {}, "outputs": {
             "is_duplicate": False, "duplicate_of": [], "strategy": "langgraph_semantic_verified",
             "rationale": "Ningún candidato trata de webhooks."},
             "expectations": {"expected_agent_strategy": "semantic_short_circuit"},
             "feedbacks": [{"name": "short_circuit_strategy", "value": "no", "rationale": "Costo extra."}]}]},
    ]

    report = render_experiment_markdown("incidentops-dedup-evals", runs)

    assert "| `dedup_heuristic_baseline` | 0.875 | 0.000 |" in report
    assert "| `dedup_langgraph_agent` | 1.000 | 0.750 |" in report
    assert "### INC-4102" in report and "**short_circuit_strategy** = `no` — Costo extra." in report
    assert "Ningún candidato trata de webhooks." in report

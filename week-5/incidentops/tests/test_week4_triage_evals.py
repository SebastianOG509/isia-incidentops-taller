"""Pruebas de aceptación de specs/006-triage-agent-evals/spec.md — 100 % offline.

Sin Gemini, sin Docker y sin servidor MLflow: scorers llamados directamente, juez solo construido y
corridas armadas con dobles en memoria (`tests/fakes.py`).
"""

import json
from types import SimpleNamespace

import pytest

from evals.run_triage_eval import (
    DATASET_PATH,
    build_classifiers,
    load_triage_dataset,
    make_predict_fn,
)
from evals.scorers.triage_scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import SEED_IDS, seed_eval_corpus
from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.domain.models import SEVERITIES, TEAMS
from tests.fakes import FakeStructuredLLM, InMemorySemanticStore

REF = {"severity": "P0", "recommended_team": "Backend-Core", "expected_agent_strategy": "langgraph_agent"}


# --- Escenario 1 -------------------------------------------------------------------------
def test_bdd_escenario_1_golden_dataset_estructuralmente_valido():
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    assert len(raw) == 10
    assert [c["case_id"] for c in raw] == [f"TRIAGE-{i:02d}" for i in range(1, 11)]
    assert len({c["inputs"]["incident_id"] for c in raw}) == 10
    for case in raw:
        assert set(case["inputs"]) == {"incident_id", "raw_text"} and case["inputs"]["raw_text"].strip()
        exp = case["expectations"]
        assert exp["severity"] in SEVERITIES and exp["recommended_team"] in TEAMS
        assert exp["expected_agent_strategy"] == "langgraph_agent"
    assert {c["expectations"]["severity"] for c in raw} == set(SEVERITIES)
    assert {c["expectations"]["recommended_team"] for c in raw} == set(TEAMS)
    assert len(load_triage_dataset()) == 10


def test_casos_del_corpus_conservan_su_id_para_evitar_fuga_del_historial():
    """Analyze E1: si TRIAGE-01..07 tuvieran un ID nuevo, el agente recuperaría su copia exacta del corpus."""
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    from_corpus = [c for c in raw if c["inputs"]["incident_id"] in set(SEED_IDS)]
    assert len(from_corpus) == 7


# --- Escenario 2 -------------------------------------------------------------------------
def test_bdd_escenario_2_exactitud_de_severidad_y_equipo():
    good = {"severity": "P0", "recommended_team": "Backend-Core"}
    bad = {"severity": "P2", "recommended_team": "Security-IAM"}

    assert severity_exact_match(outputs=good, expectations=REF).value == "yes"
    assert team_exact_match(outputs=good, expectations=REF).value == "yes"
    sev, team = severity_exact_match(outputs=bad, expectations=REF), team_exact_match(outputs=bad, expectations=REF)
    assert sev.value == team.value == "no"
    assert "'P2'" in sev.rationale and "'P0'" in sev.rationale
    assert "'Security-IAM'" in team.rationale and "'Backend-Core'" in team.rationale


# --- Escenario 3 -------------------------------------------------------------------------
def test_bdd_escenario_3_contrato_del_dominio_y_estrategia():
    ok = {"severity": "P0", "recommended_team": "Backend-Core", "strategy": "langgraph_agent"}
    assert domain_contract_and_strategy(outputs=ok, expectations=REF).value == "yes"

    cases = {
        "dominio": {**ok, "severity": "P9"},
        "equipo": {**ok, "recommended_team": "Finance"},
        "baseline": {**ok, "strategy": "heuristic_baseline"},
        "fallback": {**ok, "strategy": "heuristic_fallback"},
    }
    results = {k: domain_contract_and_strategy(outputs=v, expectations=REF) for k, v in cases.items()}
    assert all(r.value == "no" for r in results.values())
    assert "P9" in results["dominio"].rationale
    assert "degradación silenciosa" in results["fallback"].rationale


# --- Escenario 4 -------------------------------------------------------------------------
def test_bdd_escenario_4_juez_configurable_y_offline(monkeypatch):
    explicit = build_triage_rationale_judge(judge_model="gemini-2.5-flash")
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-3.8-flash")
    from_env = build_triage_rationale_judge()

    assert explicit.name == "triage_rationale_quality"
    assert explicit.model == "gemini:/gemini-2.5-flash"
    assert from_env.model == "gemini:/gemini-3.8-flash"
    assert "{{ expectations }}" not in explicit.instructions  # juez de calidad, no de exactitud (clarify Q2)


# --- Escenario 5 -------------------------------------------------------------------------
def test_bdd_escenario_5_corridas_y_predict_fn_con_dobles():
    repository, store = create_repository("sqlite:///:memory:"), InMemorySemanticStore()
    seed_eval_corpus(repository, store)
    classifiers = build_classifiers(SimpleNamespace(semantic_store=store, repository=repository))
    assert set(classifiers) == {"triage_rules_baseline", "triage_langgraph_agent"}
    assert isinstance(classifiers["triage_rules_baseline"], RuleBasedTriageClassifier)
    assert isinstance(classifiers["triage_langgraph_agent"], LangGraphTriageAgent)

    first = load_triage_dataset()[0]
    baseline = make_predict_fn(classifiers["triage_rules_baseline"])(**first["inputs"])
    assert baseline["strategy"] == "heuristic_baseline"
    assert (baseline["severity"], baseline["recommended_team"]) == ("P0", "Backend-Core")

    llm = FakeStructuredLLM(lambda prompt: {
        "severity": "P0", "component": "payments-gateway", "recommended_team": "Backend-Core",
        "duplicate_group_key": "payments-gateway:http-502", "rationale": "Caída total de cobros.",
    })
    agent = classifiers["triage_langgraph_agent"]
    agent.llm_factory = llm.factory
    output = make_predict_fn(agent)(**first["inputs"])
    assert output["strategy"] == "langgraph_agent"
    assert "INC-1001" not in output["similar_incident_ids"]  # se excluye a sí mismo del historial
    assert set(output) == {"severity", "component", "recommended_team", "duplicate_group_key",
                           "strategy", "similar_incident_ids", "rationale"}


@pytest.mark.parametrize("scorer_fn", [severity_exact_match, team_exact_match, domain_contract_and_strategy])
def test_scorers_deterministas_devuelven_feedback_con_rationale(scorer_fn):
    feedback = scorer_fn(outputs={"severity": "P0", "recommended_team": "Backend-Core",
                                  "strategy": "langgraph_agent"}, expectations=REF)
    assert feedback.value in ("yes", "no") and feedback.rationale

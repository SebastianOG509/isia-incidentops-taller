"""Semana 5 (Práctica Guiada): casos borde reales sobre el núcleo (src/domain y src/application).

Escritas con la skill qa-test-auditor: cada prueba afirma un valor de negocio (minutos, banderas, severidad,
excepción concreta) y al menos una cae si se invierte la regla que protege (p. ej. `>` estricto, 75 %, horario hábil).
La guía menciona `RepositoryNotConfiguredError`; en IncidentOps el equivalente real es
`SemanticSearchUnavailableError` (búsqueda semántica sin índice configurado o caído).
"""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from src.adapters.outbound.factory import create_repository
from src.application.services import (
    IncidentNotFoundError,
    IncidentService,
    SemanticSearchUnavailableError,
    ValidationError,
)
from src.domain import sla_calculator, triage_rules
from src.domain.models import Incident
from src.domain.sla_calculator import (
    _business_minutes_between,
    evaluate_sla_status,
    get_sla_rule_for_severity,
    normalize_timestamp,
)
from src.domain.triage_rules import EXPECTED_TRIAGE, classify_incident_report, normalize_text
from tests.fakes import InMemorySemanticStore

FRI = datetime(2026, 11, 6)  # viernes
MON = datetime(2026, 11, 9)  # lunes


def at(day: datetime, hour: int, minute: int = 0) -> datetime:
    return day.replace(hour=hour, minute=minute)


def incident(severity: str, created: datetime, status: str = "OPEN", resolved=None) -> Incident:
    return Incident("INC-Q", "q", "payments-gateway", severity, status, created, resolved_at=resolved)


# --- sla_calculator: horario hábil vs. 24/7 y bordes exactos ------------------------------
def test_p2_cuenta_solo_minutos_habiles_a_traves_del_fin_de_semana():
    evaluation = evaluate_sla_status(incident("P2", at(FRI, 17, 59)), at(MON, 8, 1))
    assert evaluation.elapsed_minutes == 2  # 1 min el viernes + 1 min el lunes


def test_p1_cuenta_reloj_continuo_24x7_en_el_mismo_intervalo():
    evaluation = evaluate_sla_status(incident("P1", at(FRI, 17, 59)), at(MON, 8, 1))
    assert evaluation.elapsed_minutes == 62 * 60 + 2


@pytest.mark.parametrize(("minutes", "breached"), [(60, False), (61, True)])
def test_incumplimiento_es_estrictamente_mayor_al_sla(minutes, breached):
    created = at(MON, 9)
    assert evaluate_sla_status(incident("P0", created), created + timedelta(minutes=minutes)).is_breached is breached


@pytest.mark.parametrize(("minutes", "escalate"), [(44, False), (45, True)])
def test_escalamiento_preventivo_al_75_por_ciento(minutes, escalate):
    created = at(MON, 9)
    evaluation = evaluate_sla_status(incident("P0", created), created + timedelta(minutes=minutes))
    assert evaluation.requires_escalation is escalate


def test_incidente_resuelto_se_mide_hasta_resolved_at_y_no_escala():
    evaluation = evaluate_sla_status(
        incident("P0", at(MON, 9), status="RESOLVED", resolved=at(MON, 11)), at(MON, 23)
    )
    assert (evaluation.elapsed_minutes, evaluation.requires_escalation) == (120, False)
    assert evaluation.remaining_minutes == -60


def test_severidad_invalida_y_referencia_anterior_a_la_creacion_lanzan_value_error():
    with pytest.raises(ValueError, match="Severidad no válida"):
        get_sla_rule_for_severity("P9")
    with pytest.raises(ValueError, match="anterior"):
        evaluate_sla_status(incident("P2", at(MON, 10)), at(MON, 9))


def test_intervalo_vacio_o_invertido_da_cero_minutos_habiles():
    assert _business_minutes_between(at(MON, 10), at(MON, 10)) == 0
    assert _business_minutes_between(at(MON, 11), at(MON, 10)) == 0


def test_normalizacion_de_zona_horaria_a_hora_local_bogota():
    aware = datetime(2026, 11, 9, 14, 0, tzinfo=timezone.utc)
    assert normalize_timestamp(aware) == at(MON, 9)
    assert normalize_timestamp(None) is None


def test_autoverificacion_adr_002_del_dominio_pasa_sus_11_casos(capsys):
    sla_calculator._run_verification()
    assert "OK: 11 casos verificados." in capsys.readouterr().out


def test_autoverificacion_sla_falla_explicitamente_si_el_calculo_se_desvia(monkeypatch):
    """Spec 007 (S101): la verificación usa `raise` explícito, así que sigue fallando aun con `python -O`."""
    real = sla_calculator.evaluate_sla_status
    monkeypatch.setattr(
        sla_calculator, "evaluate_sla_status",
        lambda incident, reference_time: replace(real(incident, reference_time=reference_time), is_breached=None),
    )
    with pytest.raises(AssertionError, match="esperado"):
        sla_calculator._run_verification()


# --- triage_rules: todas las reglas, normalización y regla genérica -----------------------
def test_las_10_clasificaciones_de_referencia_coinciden_con_el_consenso():
    samples = json.loads(triage_rules.SAMPLE_DATA_PATH.read_text(encoding="utf-8"))
    got = {s["id"]: (r.severity, r.recommended_team) for s in samples for r in [classify_incident_report(s["id"], s["raw_text"])]}
    assert got == EXPECTED_TRIAGE


def test_regla_generica_marca_consistencia_cero_y_clave_unclassified():
    result = classify_incident_report("X", "algo raro pasa con un sistema desconocido")
    assert (result.severity, result.duplicate_group_key, result.consistency_ratio) == ("P2", "reporting-api:unclassified", 0.0)


def test_normalizacion_elimina_tildes_para_reconocer_senales():
    assert normalize_text("Caída de PÁGINA") == "caida de pagina"
    assert classify_incident_report("X", "Ningún comercio puede cobrar: 502 en la pasarela de pagos").severity == "P0"


def test_auditoria_del_motor_de_triaje_pasa_10_de_10(capsys):
    triage_rules._run_triage_audit()
    assert "OK: 10/10" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("attribute", "value", "message"),
    [
        ("EXPECTED_TRIAGE", {}, "no coincide con los IDs"),
        ("EXPECTED_TRIAGE", {**EXPECTED_TRIAGE, "INC-1001": ("P3", "Platform-SRE")}, "INC-1001: esperado"),
        ("EXPECTED_DUPLICATE_GROUPS", set(), "Duplicados inesperados"),
    ],
)
def test_auditoria_de_triaje_falla_explicitamente_ante_desviaciones(monkeypatch, attribute, value, message):
    monkeypatch.setattr(triage_rules, attribute, value)
    with pytest.raises(AssertionError, match=message):
        triage_rules._run_triage_audit()


# --- IncidentService: errores, duplicados y búsqueda semántica ----------------------------
@pytest.fixture
def service():
    return IncidentService(create_repository("sqlite:///:memory:"))


def test_estado_inicial_invalido_lanza_validation_error(service):
    with pytest.raises(ValidationError, match="Estado inválido"):
        service.create_incident("t", "x", status="CLOSED")


def test_sla_de_incidente_inexistente_lanza_not_found(service):
    with pytest.raises(IncidentNotFoundError):
        service.evaluate_incident_sla("INC-NOPE")


def test_creacion_con_duplicado_abierto_sin_detector_usa_la_clave_del_dominio(service):
    text = "La pasarela de pagos devuelve 502 en todas las transacciones con tarjeta"
    service.create_incident("Cobros", text, incident_id="INC-A")
    second = service.create_incident("Cobros otra vez", text, incident_id="INC-B")
    assert (second.is_duplicate, second.duplicate_of, second.duplicate_strategy) == (True, ["INC-A"], "heuristic")


def test_fallo_al_indexar_no_aborta_el_registro_y_avisa_por_stderr(capsys):
    class BrokenStore(InMemorySemanticStore):
        def index_incident(self, *args, **kwargs):
            raise ConnectionError("pgvector caído")

    service = IncidentService(create_repository("sqlite:///:memory:"), semantic_store=BrokenStore())
    registration = service.create_incident("t", "mi cuenta aparece bloqueada", incident_id="INC-I")

    assert service.repository.get_incident("INC-I") is not None
    assert "no se indexó INC-I" in capsys.readouterr().err
    assert registration.incident.incident_id == "INC-I"


def test_busqueda_semantica_sin_store_o_con_store_caido_lanza_unavailable(service):
    with pytest.raises(SemanticSearchUnavailableError, match="no está configurada"):
        service.search_similar_incidents("pagos")
    down = IncidentService(service.repository, semantic_store=InMemorySemanticStore(fail=True))
    with pytest.raises(SemanticSearchUnavailableError, match="no respondió"):
        down.search_similar_incidents("pagos")


def test_busqueda_semantica_valida_query_y_limit(service):
    store_service = IncidentService(service.repository, semantic_store=InMemorySemanticStore())
    with pytest.raises(ValidationError):
        store_service.search_similar_incidents("   ")
    with pytest.raises(ValidationError, match="limit"):
        store_service.search_similar_incidents("pagos", limit=0)


def test_check_health_convierte_excepcion_del_repositorio_en_false():
    class ExplodingRepository:
        def check_health(self):
            raise RuntimeError("driver roto")

    assert IncidentService(ExplodingRepository()).check_health() is False

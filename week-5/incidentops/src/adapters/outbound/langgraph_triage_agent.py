"""Clasificadores de triaje (implementaciones de `TriageClassifierPort`, ADR-005).

- `RuleBasedTriageClassifier`: adapta el motor determinista del dominio (`classify_incident_report`).
- `LangGraphTriageAgent`: grafo de estados
      START → retrieve_similar_incidents → reason_triage ─(route_after_reasoning)→ END
                                                         └→ fallback_rule_based → END
  que usa el historial de incidentes (búsqueda semántica) como contexto, razona con Gemini mediante
  salida estructurada, valida el resultado contra los literales del dominio y degrada al motor de
  reglas ante cualquier fallo (sin clave, error, timeout o salida inválida).
"""

import re
import sys
from dataclasses import replace
from typing import Any, Callable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from src.adapters.outbound.langgraph_duplicate_detector import default_llm
from src.adapters.outbound.observability import configure_mlflow_tracing
from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import SEVERITIES, TEAMS, SimilarIncidentMatch, TriageResult
from src.domain.triage_rules import COMPONENTS, classify_incident_report

SIMILAR_LIMIT = 3
MIN_SIMILARITY = 0.45
KEY_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*:[a-z0-9]+(?:-[a-z0-9]+)*$")


class RuleBasedTriageClassifier:
    """Motor de reglas del dominio expuesto por el puerto (línea base y respaldo determinista)."""

    def __init__(self, strategy: str = "heuristic") -> None:
        self.strategy = strategy

    def classify(
        self, incident_id: str, raw_text: str, similar_incident_ids: tuple[str, ...] = ()
    ) -> TriageResult:
        base = classify_incident_report(incident_id, raw_text)
        return replace(base, strategy=self.strategy, similar_incident_ids=tuple(similar_incident_ids))


class TriageDecision(BaseModel):
    """Salida estructurada del LLM (se valida contra el dominio después de recibirla)."""

    severity: str = Field(description="Una de: P0, P1, P2, P3.")
    component: str = Field(description="Uno de los componentes válidos listados.")
    recommended_team: str = Field(description="Uno de los equipos válidos listados.")
    duplicate_group_key: str = Field(
        description="Formato 'componente:sintoma-en-kebab-case'; el prefijo es el componente elegido."
    )
    rationale: str = Field(description="Justificación breve (1-2 frases) basada en el impacto.")


TRIAGE_PROMPT = """Eres el clasificador de triaje de IncidentOps. Clasifica el reporte por IMPACTO REAL,
no por palabras sueltas ni por la urgencia que declare el usuario.

Criterios de severidad:
- P0: caída total de un flujo crítico (p. ej. nadie puede pagar/cobrar) o exposición de datos entre
  clientes/empresas (fuga cross-tenant, IDOR). Requiere acción inmediata 24/7.
- P1: degradación grave con riesgo de caída (errores parciales, saturación, timeouts intermitentes).
- P2: impacto acotado: un solo usuario/cuenta, lentitud sin errores, o funcionalidad secundaria.
- P3: cosmético o mantenimiento programado sin impacto operativo.

Componentes válidos (usa exactamente uno): {components}
Equipos válidos (usa exactamente uno): {teams}
Guía de equipos: pagos/checkout/backend → Backend-Core; identidad, accesos, fugas de datos → Security-IAM;
bases de datos y consultas pesadas → Data-DBA; infraestructura y certificados → Platform-SRE.

Clave de correlación: 'componente:sintoma-en-kebab-case' (p. ej. payments-gateway:http-502). Si alguno de
los incidentes históricos describe LA MISMA falla, REUTILIZA exactamente su clave; si no, crea una nueva
con ese formato, cuyo prefijo sea el componente elegido.

Incidentes históricos similares (solo como referencia de contexto; pueden no aplicar):
{history}

Reporte a clasificar ({incident_id}):
{raw_text}"""


class TriageGraphState(TypedDict, total=False):
    incident_id: str
    raw_text: str
    similar: list[SimilarIncidentMatch]
    decision: Optional[TriageDecision]
    error: Optional[str]
    result: TriageResult


class LangGraphTriageAgent:
    """Agente de triaje con recuperación de historial y respaldo determinista garantizado."""

    def __init__(
        self,
        semantic_store: Optional[IncidentSemanticSearchPort],
        fallback: RuleBasedTriageClassifier,
        repository: Optional[IncidentRepositoryPort] = None,
        llm_factory: Callable[[], Any] = default_llm,
    ) -> None:
        self.semantic_store = semantic_store
        self.fallback = fallback
        self.repository = repository
        self.llm_factory = llm_factory
        configure_mlflow_tracing()  # idempotente; no-op con MLFLOW_TRACING_ENABLED=false
        self.graph = self._build_graph()

    # --- Nodos -------------------------------------------------------------------------
    def _retrieve_similar_incidents(self, state: TriageGraphState) -> TriageGraphState:
        """Herramienta de contexto: historial completo (abiertos y resueltos). Nunca aborta."""
        if self.semantic_store is None:
            return {"similar": []}
        try:
            similar = self.semantic_store.search_similar(
                state["raw_text"],
                limit=SIMILAR_LIMIT,
                only_open=False,
                exclude_incident_id=state["incident_id"],
                min_similarity=MIN_SIMILARITY,
            )
        except Exception as exc:  # red, cuota o índice caído: se clasifica igual con el texto
            print(f"[triage-agent] historial no disponible: {exc}", file=sys.stderr)
            similar = []
        return {"similar": list(similar)[:SIMILAR_LIMIT]}

    def _describe_history(self, similar: list[SimilarIncidentMatch]) -> str:
        if not similar:
            return "(sin incidentes similares registrados)"
        lines = []
        for match in similar:
            known = self.repository.get_incident(match.incident_id) if self.repository else None
            classification = (
                f"severidad {known.severity}, equipo {known.recommended_team}, clave {known.duplicate_group_key}"
                if known is not None
                else f"componente {match.component}"
            )
            lines.append(
                f"- {match.incident_id} [{match.status}, similitud {match.similarity_score:.2f}; "
                f"{classification}]: {match.title} — {match.snippet}"
            )
        return "\n".join(lines)

    def _reason_triage(self, state: TriageGraphState) -> TriageGraphState:
        try:
            classifier = self.llm_factory().with_structured_output(TriageDecision)
            decision = classifier.invoke(
                TRIAGE_PROMPT.format(
                    components=", ".join(COMPONENTS),
                    teams=", ".join(TEAMS),
                    history=self._describe_history(state.get("similar", [])),
                    incident_id=state["incident_id"],
                    raw_text=state["raw_text"],
                )
            )
            problem = self._validate(decision)
        except Exception as exc:  # sin GEMINI_API_KEY, timeout, cuota, salida no parseable
            decision, problem = None, f"{type(exc).__name__}: {exc}"
        if problem:
            print(f"[triage-agent] respaldo determinista: {problem}", file=sys.stderr)
            return {"decision": None, "error": problem}
        return {"decision": decision, "error": None}

    @staticmethod
    def _validate(decision: Any) -> Optional[str]:
        if not isinstance(decision, TriageDecision):
            return f"salida estructurada inválida: {decision!r}"
        if decision.severity not in SEVERITIES:
            return f"severidad inválida {decision.severity!r}"
        if decision.recommended_team not in TEAMS:
            return f"equipo inválido {decision.recommended_team!r}"
        if decision.component not in COMPONENTS:
            return f"componente inválido {decision.component!r}"
        key = decision.duplicate_group_key
        if not KEY_PATTERN.match(key) or key.split(":", 1)[0] != decision.component:
            return f"clave de correlación inválida {key!r}"
        return None

    @staticmethod
    def _route_after_reasoning(state: TriageGraphState) -> str:
        return "accept" if state.get("decision") is not None else "fallback_rule_based"

    def _accept(self, state: TriageGraphState) -> TriageGraphState:
        decision = state["decision"]
        return {
            "result": TriageResult(
                incident_id=state["incident_id"],
                severity=decision.severity,
                component=decision.component,
                recommended_team=decision.recommended_team,
                duplicate_group_key=decision.duplicate_group_key,
                rationale=f"[langgraph_agent] {decision.rationale}",
                consistency_ratio=1.0,
                strategy="langgraph_agent",
                similar_incident_ids=tuple(m.incident_id for m in state.get("similar", [])),
            )
        }

    def _fallback_rule_based(self, state: TriageGraphState) -> TriageGraphState:
        similar_ids = tuple(m.incident_id for m in state.get("similar", []))
        return {"result": self.fallback.classify(state["incident_id"], state["raw_text"], similar_ids)}

    def _build_graph(self):
        graph = StateGraph(TriageGraphState)
        graph.add_node("retrieve_similar_incidents", self._retrieve_similar_incidents)
        graph.add_node("reason_triage", self._reason_triage)
        graph.add_node("accept", self._accept)
        graph.add_node("fallback_rule_based", self._fallback_rule_based)
        graph.add_edge(START, "retrieve_similar_incidents")
        graph.add_edge("retrieve_similar_incidents", "reason_triage")
        graph.add_conditional_edges(
            "reason_triage", self._route_after_reasoning, ["accept", "fallback_rule_based"]
        )
        graph.add_edge("accept", END)
        graph.add_edge("fallback_rule_based", END)
        return graph.compile()

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        try:
            final = self.graph.invoke({"incident_id": incident_id, "raw_text": raw_text})
            return final["result"]
        except Exception as exc:  # garantía final: el triaje nunca deja de responder
            print(f"[triage-agent] error inesperado en el grafo: {exc}", file=sys.stderr)
            return self.fallback.classify(incident_id, raw_text)

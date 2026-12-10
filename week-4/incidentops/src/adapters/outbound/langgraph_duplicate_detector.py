"""Detectores de duplicados abiertos (implementaciones de `DuplicateDetectorPort`).

- `HeuristicDuplicateDetector`: igualdad exacta de `duplicate_group_key` (comportamiento de la
  Semana 2), usado como respaldo determinista.
- `LangGraphDuplicateDetector`: grafo de estados
      retrieve_candidates --(route_after_retrieval)--> verify_duplicates | fallback_heuristic | END
  que recupera candidatos en el índice semántico y solo llama al LLM cuando hay candidatos.
"""

import os
import sys
from typing import Any, Callable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import DuplicateDetectionResult, SimilarIncidentMatch

CANDIDATE_LIMIT = 5
MIN_SIMILARITY = 0.50
LLM_TIMEOUT_SECONDS = 20


class HeuristicDuplicateDetector:
    """Duplicado = mismo `duplicate_group_key` en un incidente abierto (OPEN/IN_PROGRESS/ESCALATION_REQUIRED)."""

    def __init__(self, repository: IncidentRepositoryPort) -> None:
        self.repository = repository

    def detect_open_duplicates(
        self, incident_id: str, title: str, raw_text: str, duplicate_group_key: str
    ) -> DuplicateDetectionResult:
        found = self.repository.find_open_duplicates(
            duplicate_group_key, exclude_incident_id=incident_id
        )
        ids = [incident.incident_id for incident in found]
        return DuplicateDetectionResult(
            is_duplicate=bool(ids),
            duplicate_of=ids,
            strategy="heuristic",
            rationale=f"Coincidencia exacta de clave '{duplicate_group_key}' en incidentes abiertos.",
            candidate_ids=ids,
        )


# --- Salida estructurada del verificador (interna al adaptador) ------------------------
class DuplicateVerdict(BaseModel):
    """Veredicto del LLM sobre los candidatos recuperados."""

    duplicate_ids: list[str] = Field(
        default_factory=list,
        description="IDs de candidatos que describen la MISMA falla o causa raíz probable.",
    )
    rationale: str = Field(description="Justificación breve de la decisión.")


VERIFY_PROMPT = """Eres un ingeniero SRE que deduplica incidentes en IncidentOps.
Un incidente es DUPLICADO de un candidato solo si ambos describen la MISMA falla observable o la
misma causa raíz probable, aunque usen palabras distintas. NO son duplicados si solo comparten
componente, tecnología o palabras (p. ej. dos fallas distintas de Redis o del checkout con causas
diferentes).

Incidente nuevo ({incident_id}):
Título: {title}
Reporte: {raw_text}

Candidatos abiertos recuperados por similitud semántica:
{candidates}

Devuelve en duplicate_ids SOLO los IDs de candidatos que son duplicados reales (puede ser vacío)."""


class DuplicateGraphState(TypedDict, total=False):
    incident_id: str
    title: str
    raw_text: str
    duplicate_group_key: str
    candidates: list[SimilarIncidentMatch]
    retrieval_error: Optional[str]
    llm_calls: int
    result: DuplicateDetectionResult


def default_llm() -> Any:
    """`ChatGoogleGenerativeAI` desde el entorno; falla si no hay `GEMINI_API_KEY`."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY no configurada")
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        google_api_key=api_key,
        temperature=0,
        timeout=LLM_TIMEOUT_SECONDS,
        max_retries=1,
    )


class LangGraphDuplicateDetector:
    """Agente Retrieve + Verify con cortocircuito y respaldo heurístico."""

    def __init__(
        self,
        semantic_store: IncidentSemanticSearchPort,
        fallback: HeuristicDuplicateDetector,
        llm_factory: Callable[[], Any] = default_llm,
    ) -> None:
        self.semantic_store = semantic_store
        self.fallback = fallback
        self.llm_factory = llm_factory
        self.graph = self._build_graph()

    # --- Nodos -------------------------------------------------------------------------
    def _retrieve_candidates(self, state: DuplicateGraphState) -> DuplicateGraphState:
        try:
            candidates = self.semantic_store.search_similar(
                f"{state['title']}\n{state['raw_text']}",
                limit=CANDIDATE_LIMIT,
                only_open=True,
                exclude_incident_id=state["incident_id"],
                min_similarity=MIN_SIMILARITY,
            )
            return {"candidates": candidates, "retrieval_error": None}
        except Exception as exc:  # red, cuota o base vectorial caída
            print(f"[dedup-agent] fallo en retrieve_candidates: {exc}", file=sys.stderr)
            return {"candidates": [], "retrieval_error": str(exc)}

    @staticmethod
    def _route_after_retrieval(state: DuplicateGraphState) -> str:
        if state.get("retrieval_error"):
            return "fallback_heuristic"
        if not state.get("candidates"):
            return "short_circuit"
        return "verify_duplicates"

    @staticmethod
    def _short_circuit(state: DuplicateGraphState) -> DuplicateGraphState:
        return {
            "result": DuplicateDetectionResult(
                is_duplicate=False,
                duplicate_of=[],
                strategy="semantic_short_circuit",
                rationale="Sin candidatos abiertos sobre el umbral de similitud; no se consultó al LLM.",
                candidate_ids=[],
            )
        }

    def _verify_duplicates(self, state: DuplicateGraphState) -> DuplicateGraphState:
        candidates = state["candidates"]
        listing = "\n".join(
            f"- {c.incident_id} [{c.component}, {c.status}, similitud {c.similarity_score:.2f}]: "
            f"{c.title} — {c.snippet}"
            for c in candidates
        )
        try:
            verifier = self.llm_factory().with_structured_output(DuplicateVerdict)
            verdict = verifier.invoke(
                VERIFY_PROMPT.format(
                    incident_id=state["incident_id"],
                    title=state["title"],
                    raw_text=state["raw_text"],
                    candidates=listing,
                )
            )
        except Exception as exc:  # sin clave, timeout, cuota, salida inválida
            print(f"[dedup-agent] fallo en verify_duplicates: {exc}", file=sys.stderr)
            return {"llm_calls": state.get("llm_calls", 0) + 1, "retrieval_error": str(exc)}
        valid_ids = {c.incident_id for c in candidates}
        duplicates = [i for i in verdict.duplicate_ids if i in valid_ids]  # descarta alucinaciones
        return {
            "llm_calls": state.get("llm_calls", 0) + 1,
            "result": DuplicateDetectionResult(
                is_duplicate=bool(duplicates),
                duplicate_of=duplicates,
                strategy="langgraph_semantic_verified",
                rationale=verdict.rationale,
                candidate_ids=[c.incident_id for c in candidates],
            ),
        }

    @staticmethod
    def _route_after_verify(state: DuplicateGraphState) -> str:
        return "done" if state.get("result") else "fallback_heuristic"

    def _fallback_heuristic(self, state: DuplicateGraphState) -> DuplicateGraphState:
        base = self.fallback.detect_open_duplicates(
            state["incident_id"], state["title"], state["raw_text"], state["duplicate_group_key"]
        )
        return {
            "result": DuplicateDetectionResult(
                is_duplicate=base.is_duplicate,
                duplicate_of=base.duplicate_of,
                strategy="heuristic_fallback",
                rationale=f"{base.rationale} (respaldo: {state.get('retrieval_error')})",
                candidate_ids=[c.incident_id for c in state.get("candidates", [])],
            )
        }

    def _build_graph(self):
        graph = StateGraph(DuplicateGraphState)
        graph.add_node("retrieve_candidates", self._retrieve_candidates)
        graph.add_node("short_circuit", self._short_circuit)
        graph.add_node("verify_duplicates", self._verify_duplicates)
        graph.add_node("fallback_heuristic", self._fallback_heuristic)
        graph.add_edge(START, "retrieve_candidates")
        graph.add_conditional_edges(
            "retrieve_candidates",
            self._route_after_retrieval,
            ["short_circuit", "verify_duplicates", "fallback_heuristic"],
        )
        graph.add_conditional_edges(
            "verify_duplicates",
            self._route_after_verify,
            {"done": END, "fallback_heuristic": "fallback_heuristic"},
        )
        graph.add_edge("short_circuit", END)
        graph.add_edge("fallback_heuristic", END)
        return graph.compile()

    def detect_open_duplicates(
        self, incident_id: str, title: str, raw_text: str, duplicate_group_key: str
    ) -> DuplicateDetectionResult:
        final = self.graph.invoke(
            {
                "incident_id": incident_id,
                "title": title,
                "raw_text": raw_text,
                "duplicate_group_key": duplicate_group_key,
                "llm_calls": 0,
            }
        )
        self.last_llm_calls = final.get("llm_calls", 0)
        return final["result"]

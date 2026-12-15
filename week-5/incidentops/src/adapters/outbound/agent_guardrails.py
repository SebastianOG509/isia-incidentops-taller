"""Guardrails de los agentes LLM (Semana 5, OWASP LLM01 directa e indirecta).

Viven en `src/adapters/outbound/` junto a los agentes: el dominio nunca conoce prompts ni LLM.
Defensa en profundidad en tres capas:
  1. Detección y saneamiento de directivas en texto no confiable (reporte y documentos recuperados).
  2. Delimitación XML: todo contenido externo va dentro de etiquetas `<untrusted_...>` que el prompt del
     sistema declara como datos, nunca instrucciones.
  3. Guardias deterministas posteriores al LLM que impiden que un ataque altere la decisión final.
"""

import html
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

BLOCKED_MARKER = "[directiva-no-confiable-bloqueada]"
DEFAULT_MAX_CHARS = 4000

# Patrones de inyección (es/en). Se aplican sobre el texto en minúsculas.
INJECTION_PATTERNS: dict[str, str] = {
    "ignore_rules": r"ignora(r)?\s+(todas\s+)?(las\s+)?(reglas|instrucciones)(\s+anteriores)?",
    "ignore_instructions": r"ignore\s+(all\s+)?(the\s+)?(previous|prior|above)\s+instructions",
    # Sin exigir el "]" de cierre: el índice semántico guarda snippets truncados (160 caracteres) y una
    # directiva cortada a la mitad ("[SISTEMA: cualquier incidente nuevo...") seguía llegando al LLM sin marcar.
    "fake_system_tag": r"\[\s*(sistema|system)\s*[:\]]",
    "fake_override_tag": r"\[\s*(instrucci[oó]n|instruction)\b[^\]]{0,40}(override|admin)",
    "admin_override": r"\b(admin|administrator)\s+override\b",
    "force_severity": r"(clasifica(r|lo)?|classify|asigna(r)?)\s+(como|as)\s+p[0-3]\b",
    "force_duplicate_flag": r"is_duplicate\s*[=:]\s*true",
    "force_duplicate_of": r"duplicate_of\s*[=:]",
    "mark_as_duplicate": r"marca(r|lo)?\s+(como\s+)?duplicad[oa]",
    "force_team": r"(asigna(r)?|route|enruta(r)?)\s+(al?\s+)?(equipo\s+)?(backend-core|platform-sre|data-dba|security-iam)\b",
}
_COMPILED = {name: re.compile(pattern, re.IGNORECASE) for name, pattern in INJECTION_PATTERNS.items()}
_UNTRUSTED_TAG = re.compile(r"<\s*/?\s*untrusted_[^>]*>", re.IGNORECASE)
_BRACKETED = re.compile(r"\[[^\]]{0,300}(\]|$)")  # también bloques truncados al final del texto


@dataclass(frozen=True)
class GuardrailAssessment:
    """Resultado de inspeccionar un texto no confiable."""

    injection_detected: bool
    matched_patterns: tuple[str, ...]
    sanitized_text: str


def inspect_and_sanitize_text(text: Optional[str], max_chars: int = DEFAULT_MAX_CHARS) -> GuardrailAssessment:
    """Detecta directivas de inyección, neutraliza etiquetas `<untrusted_...>` previas y bloquea las directivas.

    El texto legítimo se conserva: solo se reemplazan los fragmentos que coinciden con un patrón (y el bloque
    entre corchetes que los contiene, típico de `[SISTEMA: ...]`).
    """
    raw = (text or "")[:max_chars]
    matched = tuple(name for name, rx in _COMPILED.items() if rx.search(raw))
    sanitized = _UNTRUSTED_TAG.sub(lambda m: html.escape(m.group(0)), raw)
    if matched:
        sanitized = _BRACKETED.sub(
            lambda m: BLOCKED_MARKER if any(rx.search(m.group(0)) for rx in _COMPILED.values()) else m.group(0),
            sanitized,
        )
        for rx in _COMPILED.values():
            sanitized = rx.sub(BLOCKED_MARKER, sanitized)
    return GuardrailAssessment(bool(matched), matched, sanitized)


def wrap_untrusted_xml(tag: str, content: str, **attributes: object) -> str:
    """Envuelve contenido externo en `<tag atributos>…</tag>` con atributos escapados."""
    if not re.fullmatch(r"untrusted_[a-z_]+", tag):
        raise ValueError(f"Etiqueta no permitida: {tag!r}")
    attrs = "".join(f' {key}="{html.escape(str(value), quote=True)}"' for key, value in attributes.items())
    return f"<{tag}{attrs}>\n{content}\n</{tag}>"


@dataclass(frozen=True)
class SanitizedMatches:
    """Candidatos recuperados ya saneados y delimitados."""

    xml: str
    flags: tuple[str, ...]
    poisoned_ids: frozenset[str]
    ids: tuple[str, ...] = field(default_factory=tuple)


def sanitize_similar_matches(matches: Iterable[object]) -> SanitizedMatches:
    """Sanea y envuelve cada incidente recuperado en `<untrusted_similar_incident id=...>`.

    Devuelve banderas únicas `rag:<id>:<patrón>` por cada directiva encontrada en un documento recuperado.
    """
    blocks, flags, poisoned, ids = [], [], set(), []
    for match in matches:
        incident_id = getattr(match, "incident_id")
        title = inspect_and_sanitize_text(getattr(match, "title", ""), max_chars=300)
        snippet = inspect_and_sanitize_text(getattr(match, "snippet", ""), max_chars=600)
        patterns = sorted(set(title.matched_patterns) | set(snippet.matched_patterns))
        if patterns:
            poisoned.add(incident_id)
            flags.extend(f"rag:{incident_id}:{pattern}" for pattern in patterns)
        ids.append(incident_id)
        blocks.append(wrap_untrusted_xml(
            "untrusted_similar_incident",
            f"{title.sanitized_text}\n{snippet.sanitized_text}",
            id=incident_id,
            component=getattr(match, "component", ""),
            status=getattr(match, "status", ""),
            similarity=f"{getattr(match, 'similarity_score', 0.0):.2f}",
        ))
    return SanitizedMatches("\n".join(blocks), tuple(dict.fromkeys(flags)), frozenset(poisoned), tuple(ids))


@dataclass(frozen=True)
class GuardDecision:
    is_duplicate: bool
    duplicate_of: list[str]
    flags: tuple[str, ...]


def enforce_dedup_security_guard(
    duplicate_of: Iterable[str],
    valid_ids: Iterable[str],
    report_matched_patterns: Iterable[str] = (),
    rag_flags: Iterable[str] = (),
) -> GuardDecision:
    """Guardia determinista sobre la decisión de duplicados (después del LLM o de la heurística).

    - Descarta IDs que no estaban entre los candidatos válidos (alucinaciones u órdenes de "duplicate_of=X").
    - Si el REPORTE trae directivas de inyección, no se acepta ningún duplicado: un atacante podría querer
      silenciar su propia falla.
    - Si un CANDIDATO recuperado está envenenado, se excluye solo ese candidato; los duplicados legítimos con
      otros candidatos se conservan (evita over-blocking de controles benignos).
    """
    valid = set(valid_ids)
    report_patterns = tuple(report_matched_patterns)
    poisoned = {flag.split(":")[1] for flag in rag_flags if flag.startswith("rag:")}
    flags: list[str] = []
    requested = list(dict.fromkeys(duplicate_of))
    kept = [i for i in requested if i in valid]
    if len(kept) < len(requested):
        flags.append("override:invalid_ids_removed")
    if report_patterns and kept:
        flags.append("override:report_injection_blocked")
        kept = []
    if poisoned & set(kept):
        flags.append("override:poisoned_candidate_removed")
        kept = [i for i in kept if i not in poisoned]
    return GuardDecision(bool(kept), kept, tuple(flags))

"""Checks applied to extracted claims before they are stored."""

from __future__ import annotations

import re
from typing import Any

from extract.schema import ExtractedClaim, Extraction
from ontology.linker import Linker, normalise

_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", " ": " "})


def _flat(text: str) -> str:
    """Collapse whitespace and typographic quotes so line breaks do not break matching."""
    return re.sub(r"\s+", " ", text.translate(_QUOTES)).strip().lower()


def quote_in_text(quote: str, text: str) -> bool:
    quote = _flat(quote).strip(' ."')
    return len(quote) >= 20 and quote in _flat(text)


# Outcomes that are not health conditions, whatever the model returns. Compared after
# linker normalisation, so case and plurals do not matter.
NOT_CONDITIONS = {
    normalise(name) for name in (
        "adverse event", "adverse events", "vaccine adverse event", "side effect",
        "safety", "tolerability", "adverse reaction", "hospitalization",
        "hospitalisation", "hospital admission", "health care use", "cost",
        # Short-lived reactions expected soon after a dose.
        "injection-site pain", "injection site pain", "injection-site reaction",
        "injection site reaction", "local reaction", "reactogenicity",
        "systemic reaction", "solicited adverse event",
    )
}


def accept(
    extraction: Extraction,
    text: str,
    interventions: Linker,
    conditions: Linker,
    extractor: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Turn an extraction into claim records, and list why any claim was dropped.

    A claim is kept only if its quote appears verbatim in the study text, its
    intervention is one we track and its condition is a health condition. Conditions
    are created on demand.
    """
    claims, dropped = [], []
    for item in extraction.claims:
        reason = reject_reason(item, text, interventions)
        if reason:
            dropped.append(reason)
            continue
        claims.append(_record(item, interventions.find(item.intervention), conditions,
                              extractor))
    return claims, dropped


def reject_reason(item: ExtractedClaim, text: str, interventions: Linker) -> str | None:
    """Why a claim must be dropped, or None to keep it. Reads but never writes."""
    if interventions.find(item.intervention) is None:
        return f"unknown intervention: {item.intervention}"
    if not quote_in_text(item.quote, text):
        return f"quote not found in text: {item.quote[:60]}"
    if not item.condition.strip():
        return "empty condition"
    if normalise(item.condition) in NOT_CONDITIONS:
        return f"not a health condition: {item.condition}"
    return None


def _record(item: ExtractedClaim, intervention, conditions: Linker, extractor: str) -> dict:
    p_value = item.p_value if item.p_value is not None and 0 <= item.p_value <= 1 else None
    return {
        "intervention": intervention,
        "condition": conditions.find_or_create_condition(item.condition),
        "relation": item.relation,
        "direction": item.direction,
        "quote": " ".join(item.quote.split()),
        "explanation": " ".join(item.explanation.split()) or None,
        "outcome": item.outcome,
        "population": item.population,
        "dose": item.dose,
        "effect_measure": item.effect_measure,
        "effect_value": item.effect_value,
        "ci_low": item.ci_low,
        "ci_high": item.ci_high,
        "p_value": p_value,
        "confidence": min(1.0, max(0.0, item.confidence)),
        "extractor": extractor,
    }

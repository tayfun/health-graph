"""Roll claims up into one link per intervention-condition pair.

The grade is a transparent heuristic based on study design, not a formal GRADE
assessment. It answers "what is the best kind of evidence behind this link?".
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

SYNTHESIS = {"meta_analysis", "systematic_review"}
OBSERVATIONAL = {"cohort", "case_control", "cross_sectional", "natural_experiment"}
PRECLINICAL = {"animal", "in_vitro"}

RECENT = timedelta(days=365)
NEW_LINK = timedelta(days=3 * 365)
# Share of studies that must agree for a link to have a single direction.
AGREEMENT = 0.7
# Claims at or below this extraction confidence are weak hints, such as a change in
# one group that the study never compared with the other group.
WEAK = 0.5


def compute_links(claims: list[dict[str, Any]], now: datetime | None = None) -> list[dict]:
    """Aggregate claim rows (see repo.claims_with_studies) into link records."""
    now = now or datetime.now(UTC)
    pairs: dict[tuple, list[dict]] = defaultdict(list)
    for claim in claims:
        if claim.get("is_retracted"):
            continue
        pairs[(claim["intervention"], claim["condition"])].append(claim)
    return [_link(i, c, rows, now) for (i, c), rows in pairs.items()]


def _link(intervention, condition, rows: list[dict], now: datetime) -> dict[str, Any]:
    studies: dict[Any, dict] = {}
    firm: dict[Any, list[str]] = defaultdict(list)
    weak: dict[Any, list[str]] = defaultdict(list)
    for row in rows:
        studies[row["study_id"]] = row
        is_weak = row.get("confidence", 1.0) <= WEAK
        (weak if is_weak else firm)[row["study_id"]].append(row["direction"])

    design_counts = Counter(s.get("design") or "unknown" for s in studies.values())
    # A study's firm findings decide its direction; its weak hints only when it has
    # nothing firmer to say about this pair.
    direction = _direction([_study_direction(firm.get(s) or weak[s]) for s in studies])
    dates = [s["published_at"] for s in studies.values() if s.get("published_at")]
    recent = sum(1 for d in dates if now - d <= RECENT)
    # Weak hints cannot raise the grade, whatever the design of the study.
    grade = _grade([studies[s] for s in firm], direction) if firm else (
        "preclinical" if all(s.get("design") in PRECLINICAL for s in studies.values())
        else "very_low")
    first_seen = min(dates) if dates else None
    is_new = first_seen is not None and now - first_seen <= NEW_LINK
    return {
        "intervention": intervention,
        "condition": condition,
        "evidence_grade": grade,
        "direction": direction,
        "claim_count": len(rows),
        "study_count": len(studies),
        "design_counts": dict(design_counts),
        "first_seen": first_seen,
        "last_seen": max(dates) if dates else None,
        "recent_study_count": recent,
        # Emerging: active recently, not yet well established.
        "is_emerging": grade != "high" and recent >= 1
        and (is_new or recent * 2 >= len(studies)),
    }


def _study_direction(directions: list[str]) -> str:
    return directions[0] if len(set(directions)) == 1 else "mixed"


def _direction(per_study: list[str]) -> str:
    top, count = Counter(per_study).most_common(1)[0]
    return top if count / len(per_study) >= AGREEMENT else "mixed"


def _grade(studies: list[dict], direction: str) -> str:
    # Preprints are not peer reviewed, so they cannot lift a link into the top grades.
    reviewed = Counter(s.get("design") for s in studies if not s.get("is_preprint"))
    every = Counter(s.get("design") for s in studies)
    synthesis = sum(reviewed[d] for d in SYNTHESIS)
    observational = sum(every[d] for d in OBSERVATIONAL)
    consistent = direction != "mixed"

    if all(d in PRECLINICAL for d in every):
        return "preclinical"
    if consistent and (reviewed["meta_analysis"] >= 1 or reviewed["rct"] >= 3):
        return "high"
    if synthesis >= 1 or reviewed["rct"] >= 1:
        return "moderate"
    if observational >= 1 or every["rct"] >= 1 or sum(every[d] for d in SYNTHESIS) >= 1:
        return "low"
    return "very_low"

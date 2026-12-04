"""Score extracted claims against the expected findings of one study.

Pure functions with no database or network access, so they are easy to test.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ontology.linker import normalise

WEAK = 0.5  # a claim at or below this confidence is a weak hint


@dataclass(frozen=True)
class Got:
    """One claim the extractor kept, with its condition already linked to a known name."""

    intervention: str
    condition: str
    direction: str
    confidence: float


@dataclass
class FindingResult:
    finding: dict[str, Any]
    claims: list[Got] = field(default_factory=list)

    @property
    def required(self) -> bool:
        return self.finding.get("required", True)

    @property
    def label(self) -> str:
        return f"{self.finding['intervention']} > {self.finding['condition'][0]}"

    @property
    def found(self) -> bool:
        return bool(self.claims)

    @property
    def direction_ok(self) -> bool | None:
        """Every matching claim has an accepted direction; None when nothing matched."""
        if not self.claims:
            return None
        return all(c.direction in self.finding["direction"] for c in self.claims)

    @property
    def weak_ok(self) -> bool | None:
        """Matching claims are (or are not) weak hints as expected; None when not checked."""
        weak = self.finding.get("weak")
        if weak is None or not self.claims:
            return None
        return all((c.confidence <= WEAK) == weak for c in self.claims)


@dataclass
class CaseResult:
    case_id: str
    findings: list[FindingResult]
    extras: list[Got]
    forbidden: list[Got]
    error: str | None = None

    @property
    def claims(self) -> int:
        return sum(len(f.claims) for f in self.findings) + len(self.extras) + len(self.forbidden)

    @property
    def missed(self) -> list[FindingResult]:
        return [f for f in self.findings if f.required and not f.found]

    @property
    def wrong_direction(self) -> list[FindingResult]:
        return [f for f in self.findings if f.direction_ok is False]

    @property
    def wrong_weak(self) -> list[FindingResult]:
        return [f for f in self.findings if f.weak_ok is False]

    @property
    def perfect(self) -> bool:
        return not (self.missed or self.wrong_direction or self.wrong_weak
                    or self.extras or self.forbidden or self.error)

    def signature(self) -> frozenset[tuple[str, str, str]]:
        """What was extracted, for comparing runs: (intervention, condition, direction)."""
        got = [c for f in self.findings for c in f.claims] + self.extras + self.forbidden
        return frozenset((normalise(c.intervention), normalise(c.condition), c.direction)
                         for c in got)


def _key(intervention: str, condition: str) -> tuple[str, str]:
    return normalise(intervention), normalise(condition)


def score_case(case: dict[str, Any], got: list[Got], error: str | None = None) -> CaseResult:
    """Match each claim to the first expected finding with the same intervention and an
    accepted condition name. Claims matching nothing are extras, or forbidden when their
    condition is one the case says must never be extracted."""
    results = [FindingResult(f) for f in case.get("findings", [])]
    by_key = {}
    for result in results:
        for name in result.finding["condition"]:
            by_key.setdefault(_key(result.finding["intervention"], name), result)
    never = {normalise(name) for name in case.get("not", [])}
    extras, forbidden = [], []
    for claim in got:
        match = by_key.get(_key(claim.intervention, claim.condition))
        if match is not None:
            match.claims.append(claim)
        elif normalise(claim.condition) in never:
            forbidden.append(claim)
        else:
            extras.append(claim)
    return CaseResult(case_id(case), results, extras, forbidden, error)


def case_id(case: dict[str, Any]) -> str:
    return case.get("pmid") or case.get("nct_id") or "?"


@dataclass
class Totals:
    cases: int
    perfect: int
    required: int
    found: int
    claims: int
    matched_claims: int
    directions_checked: int
    directions_ok: int
    weak_checked: int
    weak_ok: int
    forbidden: int
    errors: int

    @property
    def recall(self) -> float:
        return self.found / self.required if self.required else 1.0

    @property
    def precision(self) -> float:
        return self.matched_claims / self.claims if self.claims else 1.0

    @property
    def direction(self) -> float:
        return self.directions_ok / self.directions_checked if self.directions_checked else 1.0

    @property
    def weak(self) -> float:
        return self.weak_ok / self.weak_checked if self.weak_checked else 1.0


def totals(results: list[CaseResult]) -> Totals:
    findings = [f for r in results for f in r.findings]
    return Totals(
        cases=len(results),
        perfect=sum(r.perfect for r in results),
        required=sum(f.required for f in findings),
        found=sum(f.required and f.found for f in findings),
        claims=sum(r.claims for r in results),
        matched_claims=sum(len(f.claims) for f in findings),
        directions_checked=sum(f.direction_ok is not None for f in findings),
        directions_ok=sum(f.direction_ok is True for f in findings),
        weak_checked=sum(f.weak_ok is not None for f in findings),
        weak_ok=sum(f.weak_ok is True for f in findings),
        forbidden=sum(len(r.forbidden) for r in results),
        errors=sum(r.error is not None for r in results),
    )


def stability(runs: list[list[CaseResult]]) -> float:
    """Share of cases whose extracted (intervention, condition, direction) set was the
    same in every run."""
    if len(runs) < 2:
        return 1.0
    by_case: dict[str, set] = {}
    for run in runs:
        for result in run:
            by_case.setdefault(result.case_id, set()).add(result.signature())
    return sum(len(s) == 1 for s in by_case.values()) / len(by_case) if by_case else 1.0

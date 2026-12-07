"""Structured output the LLM must return."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Design = Literal[
    "meta_analysis", "systematic_review", "rct", "cohort", "case_control",
    "cross_sectional", "natural_experiment", "case_report", "animal", "in_vitro", "other",
]
Relation = Literal["treatment", "prevention", "risk", "association"]
Direction = Literal["beneficial", "harmful", "no_effect", "mixed"]
Kind = Literal["drug", "vaccine", "peptide", "supplement", "food", "other"]


class Triage(BaseModel):
    relevant: bool = Field(
        description="True if the text reports a finding about the effect of an "
        "intervention on a health condition or outcome."
    )
    reason: str = Field(description="One short sentence.")


class ExtractedClaim(BaseModel):
    intervention: str = Field(
        description="The drug, vaccine, peptide, supplement or food, in sentence case: "
        "a known intervention's exact name if one fits, otherwise its generic name, "
        "e.g. 'Semaglutide' or 'Influenza vaccine'."
    )
    intervention_kind: Kind
    intervention_mesh: str | None = Field(
        description="The study's MeSH term that names this same intervention, copied "
        "exactly, or null if none does."
    )
    condition: str = Field(
        description="The disease, symptom or measure of health, in sentence case: a "
        "known condition's exact name if one fits, otherwise the broadest accurate "
        "common name, e.g. 'Dementia' or 'Muscle strength'."
    )
    condition_mesh: str | None = Field(
        description="The study's MeSH term that names this same condition, copied "
        "exactly, or null if none does."
    )
    relation: Relation
    direction: Direction = Field(
        description="Effect on the patient: beneficial, harmful, no_effect or mixed."
    )
    quote: str = Field(
        description="One or two sentences copied character for character from the "
        "text that state this finding."
    )
    explanation: str = Field(
        description="One or two short sentences a 10-year-old can follow: what the "
        "study compared, what happened, and how that leads to the direction."
    )
    outcome: str | None = Field(description="The measured outcome, if stated.")
    population: str | None = Field(description="Who was studied, if stated.")
    dose: str | None = Field(description="Dose and duration, if stated.")
    effect_measure: str | None = Field(
        description="Effect measure abbreviation, e.g. HR, RR, OR, MD, SMD."
    )
    effect_value: float | None
    ci_low: float | None
    ci_high: float | None
    p_value: float | None
    confidence: float = Field(
        description="0 to 1: how clearly the text supports this claim as written."
    )


class Extraction(BaseModel):
    design: Design | None = Field(description="Study design, if it can be determined.")
    sample_size: int | None = Field(description="Number of participants, if stated.")
    claims: list[ExtractedClaim]


class Description(BaseModel):
    description: str = Field(
        description="One or two short sentences a 10-year-old can understand."
    )


class DuplicateGroup(BaseModel):
    keep: str = Field(description="The name to keep, exactly as listed.")
    merge: list[str] = Field(description="Listed names that mean the same thing as keep.")
    reason: str = Field(description="One short sentence.")


class Duplicates(BaseModel):
    groups: list[DuplicateGroup]

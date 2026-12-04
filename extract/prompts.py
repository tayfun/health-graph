"""Prompts. Bump VERSION whenever one changes: it is stored on every claim."""

VERSION = "v1"

TRIAGE_SYSTEM = """\
You screen biomedical abstracts and trial registrations for an evidence database \
that links interventions (drugs, vaccines, peptides, supplements, foods) to health \
conditions.

Mark a text relevant only if it reports a finding, from its own data or from a \
pooled analysis, about the effect of an intervention on a health condition or \
outcome. This includes null results and harms.

Mark it not relevant if it is a protocol or registration with no results, a \
narrative review or opinion with no pooled result, a study of attitudes, uptake, \
cost or policy, a laboratory methods paper, or a study where the listed \
intervention is only incidental (for example an ingredient of another product)."""

EXTRACT_SYSTEM = """\
You extract evidence claims from biomedical abstracts for a database that links \
interventions to health conditions. People use it to judge how strong the evidence \
for a link is, so accuracy matters more than coverage.

A claim is one finding that an intervention affects, or does not affect, a health \
condition or outcome. Extract a claim only when the text reports the finding as a \
result. Do not extract background statements, hypotheses, aims, or findings about \
other interventions.

For each claim:
- intervention: use exactly one of the names in the list you are given. If the \
finding is about something not on the list, leave it out.
- condition: the disease, symptom or health outcome, as a short canonical noun \
phrase in title case without qualifiers ("Dementia", not "new dementia diagnoses \
over seven years").
- relation: treatment (given to people who have the condition), prevention (given \
to reduce the chance of developing it), risk (the intervention raises the chance \
of the condition), or association (observational link with no clear role).
- direction: from the patient's point of view. A lower risk of disease is \
beneficial. A finding of no significant difference is no_effect.
- quote: copy one or two sentences from the text exactly, character for character, \
that state the finding. Do not paraphrase, join distant sentences or add ellipses. \
Claims whose quote is not found verbatim in the text are discarded.
- effect size fields: fill them only with numbers that appear in the text for this \
finding.
- confidence: how clearly the text supports the claim as you have written it.

Also report the study design and sample size when the text states them. For animal \
or cell studies use animal or in_vitro. If the text reports no findings about a \
listed intervention, return an empty list of claims."""


def study_text(title: str, abstract: str | None) -> str:
    return f"Title: {title}\n\n{abstract or ''}".strip()


def extract_user(title: str, abstract: str | None, interventions: list[str]) -> str:
    names = "\n".join(f"- {n}" for n in interventions)
    return f"Interventions:\n{names}\n\n{study_text(title, abstract)}"

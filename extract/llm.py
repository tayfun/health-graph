"""Claude API calls for triage and extraction."""

from __future__ import annotations

import os

import anthropic

from extract import prompts
from extract.schema import Description, Duplicates, Extraction, Triage

TRIAGE_MODEL = os.environ.get("HG_TRIAGE_MODEL", "claude-haiku-5-5")
EXTRACT_MODEL = os.environ.get("HG_EXTRACT_MODEL", "claude-opus-5-5")


class Declined(Exception):
    """The model stopped without a usable answer (refusal or truncated output)."""


class Claude:
    """Thin wrapper so the pipeline can be tested with a fake."""

    def __init__(self, extract_model: str | None = None) -> None:
        self.client = anthropic.Anthropic()
        self.extract_model = extract_model or EXTRACT_MODEL

    @property
    def extractor(self) -> str:
        return f"{self.extract_model}/{prompts.VERSION}"

    def triage(self, title: str, abstract: str | None) -> Triage:
        response = self.client.messages.parse(
            model=TRIAGE_MODEL,
            max_tokens=1024,
            output_config={"effort": "low"},
            system=prompts.TRIAGE_SYSTEM,
            messages=[{"role": "user", "content": prompts.study_text(title, abstract)}],
            output_format=Triage,
        )
        return _parsed(response)

    def describe(self, name: str, kind: str | None = None) -> str:
        """A plain-language explanation of an intervention or condition."""
        response = self.client.messages.parse(
            model=TRIAGE_MODEL,
            max_tokens=1024,
            output_config={"effort": "low"},
            system=prompts.DESCRIBE_SYSTEM,
            messages=[{"role": "user", "content": prompts.describe_user(name, kind)}],
            output_format=Description,
        )
        return _parsed(response).description.strip()

    def duplicates(self, names: list[str], seeded: set[str],
                   table: str = "condition") -> Duplicates:
        """Groups of condition (or intervention) names that mean the same thing."""
        response = self.client.messages.parse(
            model=self.extract_model,
            max_tokens=8000,
            output_config={"effort": "medium"},
            system=prompts.DUPLICATES[table],
            messages=[{"role": "user",
                       "content": prompts.duplicates_user(names, seeded, table)}],
            output_format=Duplicates,
        )
        return _parsed(response)

    def extract(self, title: str, abstract: str | None, interventions: list[str],
                conditions: list[str], mesh: list[str] | None = None) -> Extraction:
        """Claims from one study. interventions and conditions are the names known
        already; mesh is the study's MeSH terms."""
        response = self.client.beta.messages.parse(
            model=self.extract_model,
            max_tokens=16000,
            output_config={"effort": "medium"},
            # If the model declines a request, the API re-runs it on a fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            # The instructions and the name lists are the same for every study in a
            # run, so they are cached; only the study text is new on each call.
            system=[{"type": "text", "text": prompts.EXTRACT_SYSTEM,
                     "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompts.extract_lists(interventions, conditions),
                 "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": prompts.study_message(title, abstract, mesh)},
            ]}],
            output_format=Extraction,
        )
        return _parsed(response)


def _parsed(response):
    if response.stop_reason in ("refusal", "max_tokens") or response.parsed_output is None:
        raise Declined(response.stop_reason)
    return response.parsed_output

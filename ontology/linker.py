"""Entity linking: map a name from a paper to an intervention or condition record."""

from __future__ import annotations

import re
from typing import Any

from surrealdb import RecordID, Surreal

from db import repo


def normalise(text: str) -> str:
    """Case, punctuation and plural-insensitive key for matching names."""
    text = re.sub(r"['’]", "", text.lower())
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    return " ".join(_singular(w) for w in words)


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"  # myopathies -> myopathy
    if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


class Linker:
    """Resolves names against the known terms of one table."""

    def __init__(self, db: Surreal, table: str):
        self.db = db
        self.table = table
        self.index: dict[str, RecordID] = {}
        for row in repo.list_terms(db, table):
            self._add(row)

    def _add(self, row: dict[str, Any]) -> None:
        for term in [row["name"], *row.get("synonyms", [])]:
            self.index.setdefault(normalise(term), row["id"])

    def find(self, name: str) -> RecordID | None:
        return self.index.get(normalise(name))

    def find_or_create_condition(self, name: str) -> RecordID:
        """Conditions are open-ended: unknown ones are created from the extracted name."""
        if self.table != "condition":
            raise ValueError("only conditions are created on demand")
        found = self.find(name)
        if found:
            return found
        display = name.strip()
        # Sentence case, but leave a leading symbol such as the Greek α alone.
        if display[:1].isascii() and display[:1].islower():
            display = display[0].upper() + display[1:]
        rid = repo.upsert_condition(self.db, display)
        self.index[normalise(name)] = rid
        return rid

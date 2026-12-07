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
        # MeSH code to record, and the records that have a MeSH code.
        self.by_mesh: dict[str, RecordID] = {}
        self.coded: set[RecordID] = set()
        for row in repo.list_terms(db, table):
            self._add(row)

    def _add(self, row: dict[str, Any]) -> None:
        for term in [row["name"], *row.get("synonyms", [])]:
            self.index.setdefault(normalise(term), row["id"])
        for xref in row.get("xrefs") or []:
            if xref.get("system") == "mesh":
                self.by_mesh.setdefault(xref["code"], row["id"])
                self.coded.add(row["id"])

    def find(self, name: str) -> RecordID | None:
        return self.index.get(normalise(name))

    def find_or_create(self, name: str, mesh: dict[str, Any] | None = None,
                       kind: str | None = None) -> RecordID:
        """The record for a name from a paper, created if it is new. mesh is the MeSH
        term ({code, name}) the paper is indexed under for the same thing, if any,
        and kind is needed to create an intervention.

        A known name wins. An unknown name whose MeSH code a record already has is
        that record under another name, and becomes its synonym: this is how
        "Ozempic" and "Semaglutide" end up on one page. A record without a MeSH
        code takes the first one it is seen with."""
        code = mesh["code"] if mesh else None
        xref = {"system": "mesh", "code": code} if code else None
        found = self.find(name)
        if found is None and code in self.by_mesh:
            found = self.by_mesh[code]
            repo.add_names(self.db, found, [name.strip()])
        elif found is None:
            display = name.strip()
            # Sentence case, but leave a leading symbol such as the Greek α alone.
            if display[:1].isascii() and display[:1].islower():
                display = display[0].upper() + display[1:]
            xrefs = [xref] if xref else None
            if self.table == "condition":
                found = repo.upsert_condition(self.db, display, xrefs=xrefs)
            else:
                found = repo.upsert_intervention(self.db, display, kind, xrefs=xrefs)
        elif code and found not in self.coded and code not in self.by_mesh:
            repo.add_names(self.db, found, [], xref)
        self.index.setdefault(normalise(name), found)
        if code and found not in self.coded and code not in self.by_mesh:
            self.by_mesh[code] = found
            self.coded.add(found)
        return found

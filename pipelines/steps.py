"""Pipeline steps. Each is safe to re-run."""

from __future__ import annotations

from typing import Any

from surrealdb import Surreal

from db import repo
from ingest import ctgov, pubmed
from ingest.common import client
from ontology import seed


def ingest(db: Surreal, limit: int = 50, only: str | None = None) -> dict[str, Any]:
    """Fetch recent studies for each seed intervention from PubMed and ClinicalTrials.gov."""
    stats: dict[str, Any] = {}
    with client() as http:
        for item in seed.load()["interventions"]:
            if only and only.lower() not in item["name"].lower():
                continue
            terms = item["search_terms"]
            created = seen = 0
            pmids = pubmed.search(http, pubmed.build_query(terms), limit)
            for study in pubmed.fetch(http, pmids):
                seen += 1
                created += repo.upsert_study(db, study)[1]
            for study in ctgov.fetch(http, terms, limit):
                seen += 1
                created += repo.upsert_study(db, study)[1]
            stats[item["name"]] = {"seen": seen, "new": created}
    return stats

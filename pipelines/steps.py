"""Pipeline steps. Each is safe to re-run."""

from __future__ import annotations

from typing import Any

from surrealdb import Surreal

from db import repo
from extract import prompts, validate
from extract.llm import Declined
from ingest import ctgov, pubmed
from ingest.common import client
from ontology import seed
from ontology.linker import Linker
from scoring import grade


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


def triage(db: Surreal, llm, limit: int = 100) -> dict[str, int]:
    """Decide which pending studies report an intervention-outcome finding."""
    stats = {"relevant": 0, "irrelevant": 0, "skipped": 0}
    for study in repo.studies_by_triage(db, "pending", limit):
        # A registered trial with no posted results has nothing to extract yet.
        if study["source"] == "ctgov" and not study.get("has_results"):
            verdict = "irrelevant"
        elif not study.get("abstract"):
            verdict = "irrelevant"
        else:
            try:
                relevant = llm.triage(study["title"], study["abstract"]).relevant
            except Declined:
                stats["skipped"] += 1
                continue
            verdict = "relevant" if relevant else "irrelevant"
        repo.set_triage(db, study["id"], verdict)
        stats[verdict] += 1
    return stats


def extract(db: Surreal, llm, limit: int = 100) -> dict[str, int]:
    """Extract claims from relevant studies that have not been processed yet."""
    interventions = Linker(db, "intervention")
    conditions = Linker(db, "condition")
    names = [row["name"] for row in repo.list_terms(db, "intervention")]
    stats = {"studies": 0, "claims": 0, "dropped": 0, "skipped": 0}
    for study in repo.studies_to_extract(db, limit):
        try:
            result = llm.extract(study["title"], study.get("abstract"), names)
        except Declined:
            stats["skipped"] += 1
            continue
        text = prompts.study_text(study["title"], study.get("abstract"))
        claims, dropped = validate.accept(result, text, interventions, conditions, llm.extractor)
        repo.replace_claims(db, study["id"], claims)
        repo.mark_extracted(db, study["id"], result.design, result.sample_size)
        stats["studies"] += 1
        stats["claims"] += len(claims)
        stats["dropped"] += len(dropped)
    return stats


def aggregate(db: Surreal) -> dict[str, int]:
    """Recompute every link from the current claims."""
    links = grade.compute_links(repo.claims_with_studies(db))
    return {"links": repo.replace_links(db, links)}

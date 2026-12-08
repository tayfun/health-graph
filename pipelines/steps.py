"""Pipeline steps. Each is safe to re-run."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Any

from surrealdb import Surreal

from db import repo
from extract import prompts, validate
from extract.llm import Declined
from ingest import ctgov, icite, pubmed
from ingest.common import client
from ontology import seed
from ontology.linker import Linker
from pipelines.progress import Progress
from scoring import grade

# How far back to page through search results looking for studies not stored yet.
MAX_SCAN = 2000
# The "impactful" search looks at strong studies from this many recent days, and
# keeps the most cited of up to POOL times limit candidates.
RECENT_DAYS = 3 * 365
POOL = 8


def _say(text: str) -> None:
    """A progress line, on stderr like the per-study lines of triage and extract."""
    print(text, file=sys.stderr, flush=True)


def ingest(db: Surreal, limit: int = 50, only: str | None = None) -> dict[str, Any]:
    """Fetch studies for each seed intervention that are not stored yet, up to limit
    from each of four searches:

    - newest: the newest PubMed papers;
    - impactful: meta-analyses, systematic reviews and randomised trials from the
      last three years, most cited first (citation counts from iCite);
    - strongest: those study types from any year, most relevant first;
    - trials: ClinicalTrials.gov trials with posted results.

    Each run goes further back, past what earlier runs stored."""
    stats: dict[str, Any] = {}
    items = [item for item in seed.load()["interventions"]
             if not only or only.lower() in item["name"].lower()]
    with client() as http, Progress("ingest", len(items), noun="interventions",
                                    foldable=False) as progress:
        for item in items:
            terms = item["search_terms"]
            strong = pubmed.build_query(terms, strong=True)
            newest = _new_pmids(db, http, pubmed.build_query(terms), "pub_date", limit)
            counts = {"newest": _store(db, http, newest)}
            recent = _new_pmids(db, http, strong, "relevance", limit * POOL, RECENT_DAYS)
            counts["impactful"] = _store(db, http, _most_cited(http, recent, limit))
            counts["strongest"] = _store(
                db, http, _new_pmids(db, http, strong, "relevance", limit))
            counts["trials"] = _new_trials(db, http, terms, limit)
            stats[item["name"]] = counts
            progress.report("ingested", f"{item['name']}: " + ", ".join(
                f"{n} {search}" for search, n in counts.items()) + " new")
    return stats


def ingest_top(db: Surreal, want: int, days: int = RECENT_DAYS) -> dict[str, int]:
    """Store the want most important recent studies on any topic that are not stored
    yet: PubMed meta-analyses, systematic reviews and randomised trials from the last
    days days, ranked by citations per year (from iCite). No list of interventions
    or diseases is involved; triage then decides which are in scope.

    Each run takes the next most cited, past what earlier runs stored. A first run
    looks up the citation rate of every candidate, which takes several minutes;
    the rates are kept on disk for later runs."""
    with client() as http:
        today = date.today()
        _say(f"ingest: asking PubMed for strong studies from the last {days} days")
        with Progress("search", days + 1, noun="days", foldable=False) as searched:
            found = list(dict.fromkeys(pubmed.search_dates(
                http, pubmed.STRONG_QUERY, today - timedelta(days=days), today,
                lambda span: searched.tick(searched.done + span))))
        stored = repo.stored_pmids(db)
        new = [pmid for pmid in found if pmid not in stored]
        _say(f"ingest: {len(found):,} found, {len(new):,} not stored yet. "
             "Looking up how often each is cited")
        lookups: list[Progress] = []

        def looked_up(done: int, total: int) -> None:
            if not lookups:
                lookups.append(Progress("citations", total, noun="papers", foldable=False))
            lookups[0].tick(done)

        rate = icite.rates(http, new, looked_up)
        for bar in lookups:
            bar.close()
        best = sorted(new, key=lambda pmid: -rate[pmid])[:want]
        created = 0
        with Progress("ingest", len(best)) as progress:
            for study in pubmed.fetch(http, best):
                created += repo.upsert_study(db, study)[1]
                progress.report("stored", study["title"], study.get("abstract"),
                                f"{rate[study['pmid']]:.0f} citations a year.")
        return {"candidates": len(found), "not_stored": len(new), "stored": created}


def add_mesh(db: Surreal) -> dict[str, int]:
    """Fetch MeSH terms for stored PubMed studies that have none: those stored
    before the terms were kept, and those too new to have been indexed then."""
    pmids = repo.pmids_without_mesh(db)
    _say(f"mesh: fetching terms for {len(pmids):,} studies that have none")
    updated = 0
    with client() as http, Progress("mesh", len(pmids), foldable=False) as progress:
        for seen, study in enumerate(pubmed.fetch(http, pmids), start=1):
            if study.get("mesh"):
                repo.set_mesh(db, study["pmid"], study["mesh"])
                updated += 1
            progress.tick(seen)
    return {"without_mesh": len(pmids), "updated": updated}


def _store(db: Surreal, http, pmids: list[str]) -> int:
    """Fetch and store PubMed papers; returns how many were new."""
    return sum(repo.upsert_study(db, study)[1] for study in pubmed.fetch(http, pmids))


def _most_cited(http, pmids: list[str], want: int) -> list[str]:
    """The want most cited of pmids; ties keep PubMed's relevance order."""
    counts = icite.citations(http, pmids)
    return sorted(pmids, key=lambda p: -counts[p])[:want]


def _new_pmids(db: Surreal, http, query: str, sort: str, want: int,
               days: int | None = None) -> list[str]:
    """Page through PubMed results until want IDs are found that are not stored yet."""
    found: list[str] = []
    start = 0
    while len(found) < want and start < MAX_SCAN:
        page, total = pubmed.search(http, query, 100, sort, start, days)
        if not page:
            break
        known = repo.existing_ids(db, "pmid", page)
        found += [pmid for pmid in page if pmid not in known][:want - len(found)]
        start += len(page)
        if start >= total:
            break
    return found


def _new_trials(db: Surreal, http, terms: list[str], want: int) -> int:
    """Store up to want trials with posted results that are not stored yet."""
    created = scanned = 0
    for page, ref in ctgov.search(http, terms):
        studies = [s for s in (ctgov.parse(raw) for raw in page) if s]
        known = repo.existing_ids(db, "nct_id", [s["nct_id"] for s in studies])
        for study in studies:
            if study["nct_id"] in known or created >= want:
                continue
            created += repo.upsert_study(db, {**study, "raw_ref": ref})[1]
        scanned += len(page)
        if created >= want or scanned >= MAX_SCAN:
            break
    return created


# Model calls run in parallel; database writes stay on the calling thread.
LLM_WORKERS = int(os.environ.get("HG_LLM_WORKERS", "8"))


def _ask_all(items: list[dict[str, Any]], ask: Callable[[dict[str, Any]], Any],
             ) -> Iterator[tuple[dict[str, Any], Future]]:
    """Run ask on each item in a thread pool and yield (item, future) as each finishes."""
    pool = ThreadPoolExecutor(max_workers=LLM_WORKERS)
    try:
        futures = {pool.submit(ask, item): item for item in items}
        for future in as_completed(futures):
            yield futures[future], future
    finally:
        # On Ctrl-C or an error, drop queued calls instead of waiting for them.
        pool.shutdown(wait=False, cancel_futures=True)


def triage(db: Surreal, llm, limit: int = 100, details: bool = False) -> dict[str, int]:
    """Decide which pending studies report an intervention-outcome finding."""
    stats = {"relevant": 0, "irrelevant": 0, "skipped": 0}
    studies = repo.studies_by_triage(db, "pending", limit)
    with Progress("triage", len(studies), details) as progress:
        to_ask = []
        for study in studies:
            # A registered trial with no posted results has nothing to extract yet.
            if study["source"] == "ctgov" and not study.get("has_results"):
                reason = "Registered trial with no posted results."
            elif not study.get("abstract"):
                reason = "No abstract."
            else:
                to_ask.append(study)
                continue
            repo.set_triage(db, study["id"], "irrelevant")
            stats["irrelevant"] += 1
            progress.report("irrelevant", study["title"], study.get("abstract"), reason)
        for study, answer in _ask_all(to_ask, lambda s: llm.triage(s["title"], s["abstract"])):
            try:
                result = answer.result()
            except Declined as declined:
                stats["skipped"] += 1
                progress.report("skipped", study["title"], study["abstract"],
                                f"Model stopped without an answer ({declined}).")
                continue
            verdict = "relevant" if result.relevant else "irrelevant"
            repo.set_triage(db, study["id"], verdict)
            stats[verdict] += 1
            progress.report(verdict, study["title"], study["abstract"], result.reason)
    return stats


def extract(db: Surreal, llm, limit: int = 100, details: bool = False,
            redo: bool = False) -> dict[str, int]:
    """Extract claims from relevant studies that have not been processed yet.

    With redo, also re-extract studies done by an older model or prompt version."""
    interventions = Linker(db, "intervention")
    conditions = Linker(db, "condition")
    names = repo.known_terms(db, "intervention", seed.intervention_names(), llm.extractor)
    known = repo.known_terms(db, "condition", seed.condition_names(), llm.extractor)
    stats = {"studies": 0, "claims": 0, "dropped": 0, "skipped": 0}
    studies = repo.studies_to_extract(db, limit, llm.extractor if redo else None)
    with Progress("extract", len(studies), details) as progress:
        for study, answer in _ask_all(
                studies, lambda s: llm.extract(
                    s["title"], s.get("abstract"), names, known,
                    [term["name"] for term in s.get("mesh") or []])):
            try:
                result = answer.result()
            except Declined as declined:
                stats["skipped"] += 1
                progress.report("skipped", study["title"], study.get("abstract"),
                                f"Model stopped without an answer ({declined}).")
                continue
            text = prompts.study_text(study["title"], study.get("abstract"))
            claims, dropped = validate.accept(
                result, text, interventions, conditions, llm.extractor, study.get("mesh"))
            repo.replace_claims(db, study["id"], claims)
            repo.mark_extracted(db, study["id"], result.design, result.sample_size,
                                llm.extractor)
            stats["studies"] += 1
            stats["claims"] += len(claims)
            stats["dropped"] += len(dropped)
            found = sorted({f"{c['intervention'].id} > {c['condition'].id}" for c in claims})
            progress.report(f"{len(claims)} claims", study["title"], study.get("abstract"),
                            "; ".join(filter(None, [
                                "Findings: " + ", ".join(found) if found else None,
                                "Dropped: " + "; ".join(dropped) if dropped else None])))
    return stats


def describe(db: Surreal, llm, limit: int = 100, details: bool = False) -> dict[str, int]:
    """Write a plain-language description for interventions and conditions that lack one.

    Seeded terms come with hand-written descriptions; this covers the ones that
    extraction creates from the names used in papers."""
    stats = {"described": 0, "skipped": 0}
    terms = [row for table in ("intervention", "condition")
             for row in repo.missing_descriptions(db, table, limit)][:limit]
    with Progress("describe", len(terms), details, noun="terms") as progress:
        for term, answer in _ask_all(terms, lambda t: llm.describe(t["name"], t.get("kind"))):
            try:
                text = answer.result()
            except Declined as declined:
                stats["skipped"] += 1
                progress.report("skipped", term["name"], None,
                                f"Model stopped without an answer ({declined}).")
                continue
            repo.set_description(db, term["id"], text)
            stats["described"] += 1
            progress.report("described", term["name"], text)
    return stats


_SEEDED = {"condition": seed.condition_names, "intervention": seed.intervention_names}


def merge(db: Surreal, source: str, target: str) -> dict[str, Any]:
    """Merge one condition into another, or one intervention into another, by name
    or synonym, then recompute links.

    A seeded one cannot be merged away, since seeding would bring it back: add its
    name as a synonym in ontology/seeds.json instead."""
    for table in ("condition", "intervention"):
        linker = Linker(db, table)
        found = {name: linker.find(name) for name in (source, target)}
        if all(found.values()):
            break
    else:
        raise SystemExit(f"No condition or intervention has both names: {source}, {target}.")
    if found[source] == found[target]:
        raise SystemExit(f"{source} and {target} are already the same {table}.")
    if found[source] in {linker.find(name) for name in _SEEDED[table]()}:
        raise SystemExit(f"{source} is seeded: merge the other way, or edit "
                         "ontology/seeds.json.")
    moved = repo.merge_term(db, found[source], found[target])
    return {"claims_moved": moved, **aggregate(db)}


def duplicates(db: Surreal, llm) -> list[dict[str, Any]]:
    """Ask the model which conditions, and which interventions, look like the same
    one, and print the merge command for each. Nothing is changed: review them and
    run the ones you agree with."""
    suggestions = []
    for table in ("condition", "intervention"):
        names = sorted(row["name"] for row in repo.list_terms(db, table))
        linker = Linker(db, table)
        for group in llm.duplicates(names, set(_SEEDED[table]()), table).groups:
            if linker.find(group.keep) is None:
                continue
            for name in group.merge:
                if linker.find(name) in (None, linker.find(group.keep)):
                    continue
                suggestions.append({"merge": name, "into": group.keep, "reason": group.reason})
                print(f'uv run --env-file .env python -m pipelines.run merge "{name}" --into "{group.keep}"'
                      f"   # {group.reason}", flush=True)
    return suggestions


def aggregate(db: Surreal) -> dict[str, int]:
    """Recompute every link from the current claims, and delete conditions and
    interventions that no claim uses any more (re-extraction can leave some behind).
    Seeded ones stay."""
    links = grade.compute_links(repo.claims_with_studies(db))
    return {"links": repo.replace_links(db, links),
            "conditions_removed": repo.prune_terms(db, "condition", seed.condition_names()),
            "interventions_removed": repo.prune_terms(
                db, "intervention", seed.intervention_names())}

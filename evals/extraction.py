"""Run the extractor on the test set and score it against the expected findings.

    uv run --env-file .env python -m evals.extraction [--runs N] [--model M] [--only ID]

Studies are read from the database by ID; nothing is written to it. The extractor is
offered only the seeded names, and only claims about the seeded interventions are
scored, so results do not depend on what earlier extractions left in the database. Each run's claims and scores are saved under
data/evals/ for comparing later.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from db import repo
from db.client import connect
from evals.score import CaseResult, Got, case_id, score_case, stability, totals
from extract import prompts
from extract.llm import Claude, Declined
from extract.validate import reject_reason
from ontology import seed
from ontology.linker import Linker

CASES = Path(__file__).with_name("extraction.json")
RESULTS = Path("data/evals")


def load_cases(only: list[str] | None = None) -> list[dict[str, Any]]:
    cases = json.loads(CASES.read_text())["cases"]
    return [c for c in cases if not only or case_id(c) in only]


def load_studies(db, cases: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    studies = {}
    for case in cases:
        rid = repo.find_study(db, pmid=case.get("pmid"), nct_id=case.get("nct_id"))
        if rid is None:
            sys.exit(f"Study {case_id(case)} is not in the database: run ingest first.")
        studies[case_id(case)] = repo.get_record(db, rid)
    return studies


def kept_claims(extraction, text: str, interventions: Linker, conditions: Linker,
                names: dict) -> tuple[list[Got], list[str]]:
    """The claims the pipeline would store, with conditions resolved to known names
    (so synonyms count), and the reasons for any it would drop."""
    got, dropped = [], []
    seeded = {interventions.find(name) for name in seed.intervention_names()}
    for item in extraction.claims:
        reason = reject_reason(item, text, interventions)
        if not reason and interventions.find(item.intervention) not in seeded:
            # The expected findings cover the seeded interventions only.
            reason = f"not scored, another intervention: {item.intervention}"
        if reason:
            dropped.append(reason)
            continue
        rid = conditions.find(item.condition)
        got.append(Got(names[interventions.find(item.intervention)],
                       names.get(rid, item.condition.strip()),
                       item.direction, item.confidence))
    return got, dropped


def run_once(llm, cases, studies, tracked: list[str], interventions, conditions, names,
             workers: int) -> tuple[list[CaseResult], list[dict[str, Any]]]:
    known = seed.condition_names()

    def ask(case):
        study = studies[case_id(case)]
        return llm.extract(study["title"], study.get("abstract"), tracked, known,
                           [term["name"] for term in study.get("mesh") or []])

    results, raw = [], []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        answers = [(case, pool.submit(ask, case)) for case in cases]
        for case, answer in answers:
            study = studies[case_id(case)]
            text = prompts.study_text(study["title"], study.get("abstract"))
            try:
                extraction = answer.result()
            except Declined as declined:
                results.append(score_case(case, [], error=f"declined ({declined})"))
                raw.append({"case": case_id(case), "error": str(declined)})
                continue
            got, dropped = kept_claims(extraction, text, interventions, conditions, names)
            results.append(score_case(case, got))
            raw.append({"case": case_id(case), "dropped": dropped,
                        "claims": [c.model_dump() for c in extraction.claims]})
    return results, raw


def report(results: list[CaseResult], out=sys.stdout) -> None:
    for r in results:
        problems = []
        if r.error:
            problems.append(f"error: {r.error}")
        problems += [f"missed {f.label}" for f in r.missed]
        problems += [f"direction {f.label}: got "
                     f"{', '.join(sorted({c.direction for c in f.claims}))}, "
                     f"want {' or '.join(f.finding['direction'])}" for f in r.wrong_direction]
        problems += [f"{'not ' if f.finding['weak'] else ''}expected a weak hint for {f.label}: "
                     f"confidence {', '.join(str(c.confidence) for c in f.claims)}"
                     for f in r.wrong_weak]
        problems += [f"must not extract {c.intervention} > {c.condition}" for c in r.forbidden]
        problems += [f"extra {c.intervention} > {c.condition} ({c.direction})"
                     for c in r.extras]
        print(f"{'ok  ' if r.perfect else 'FAIL'} {r.case_id}", file=out)
        for p in problems:
            print(f"       {p}", file=out)


def summary(t, out=sys.stdout) -> None:
    print(f"\n{t.perfect}/{t.cases} studies perfect", file=out)
    print(f"recall     {t.recall:6.1%}  ({t.found}/{t.required} required findings found)",
          file=out)
    print(f"precision  {t.precision:6.1%}  ({t.matched_claims}/{t.claims} claims expected)",
          file=out)
    print(f"direction  {t.direction:6.1%}  ({t.directions_ok}/{t.directions_checked})", file=out)
    print(f"weak hints {t.weak:6.1%}  ({t.weak_ok}/{t.weak_checked})", file=out)
    print(f"forbidden  {t.forbidden}   errors {t.errors}", file=out)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--runs", type=int, default=1, help="repeat to measure stability")
    parser.add_argument("--model", help="extract model (default HG_EXTRACT_MODEL)")
    parser.add_argument("--only", nargs="+", metavar="ID", help="PubMed or NCT IDs")
    parser.add_argument("--workers", type=int,
                        default=int(os.environ.get("HG_LLM_WORKERS", "8")))
    args = parser.parse_args(argv)

    cases = load_cases(args.only)
    llm = Claude(args.model)
    with connect() as db:
        studies = load_studies(db, cases)
        tracked = seed.intervention_names()
        interventions = Linker(db, "intervention")
        conditions = Linker(db, "condition")
        names = {row["id"]: row["name"]
                 for table in ("intervention", "condition")
                 for row in repo.list_terms(db, table)}

    runs, raws = [], []
    for n in range(args.runs):
        print(f"\n== {llm.extractor}, run {n + 1}/{args.runs}, {len(cases)} studies",
              flush=True)
        results, raw = run_once(llm, cases, studies, tracked, interventions, conditions,
                                names, args.workers)
        report(results)
        summary(totals(results))
        runs.append(results)
        raws.append(raw)

    if args.runs > 1:
        every = [r for run in runs for r in run]
        print(f"\n== all {args.runs} runs")
        summary(totals(every))
        print(f"stable     {stability(runs):6.1%}  (same claims in every run)")

    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"extraction-{llm.extractor.replace('/', '-')}-{stamp}.json"
    path.write_text(json.dumps({
        "extractor": llm.extractor,
        "runs": [{"totals": vars(totals(run)), "studies": raw}
                 for run, raw in zip(runs, raws, strict=True)],
        "stability": stability(runs),
    }, indent=2, default=str))
    print(f"\nSaved {path}")


if __name__ == "__main__":
    main()

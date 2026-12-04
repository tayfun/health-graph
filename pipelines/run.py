"""Command line entry point: python -m pipelines.run <step>."""

from __future__ import annotations

import argparse
import json

from db import repo
from db.client import apply_schema, connect
from ontology import seed
from pipelines import steps

STEPS = ("schema", "seed", "ingest", "triage", "extract", "describe", "aggregate", "stats",
         "all")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Health Graph pipeline steps.")
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("--limit", type=int, default=50,
                        help="studies per source and intervention (ingest), "
                             "or items per run (triage, extract, describe)")
    parser.add_argument("--only", help="ingest only interventions whose name contains this")
    parser.add_argument("--redo", action="store_true",
                        help="extract: also re-extract studies done by an older prompt version")
    parser.add_argument("--details", action="store_true",
                        help="triage, extract, describe: start unfolded (press d to toggle)")
    args = parser.parse_args()

    with connect() as db:
        for step in STEPS[:-2] if args.step == "all" else (args.step,):
            print(f"{step}: {json.dumps(_run(db, step, args), default=str)}", flush=True)


def _run(db, step: str, args) -> object:
    if step == "schema":
        return {"statements": apply_schema(db)}
    if step == "seed":
        return seed.apply(db)
    if step == "ingest":
        return steps.ingest(db, args.limit, args.only)
    if step == "aggregate":
        return steps.aggregate(db)
    if step == "stats":
        return repo.counts(db)
    from extract.llm import Claude  # needs API credentials, so import only when used

    llm = Claude()
    if step == "extract":
        return steps.extract(db, llm, args.limit, args.details, args.redo)
    run = {"triage": steps.triage, "describe": steps.describe}[step]
    return run(db, llm, args.limit, args.details)


if __name__ == "__main__":
    main()

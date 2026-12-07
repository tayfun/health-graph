"""Command line entry point: python -m pipelines.run <step>."""

from __future__ import annotations

import argparse
import json

from db import repo
from db.client import apply_schema, connect
from ontology import seed
from pipelines import steps

STEPS = ("schema", "seed", "ingest", "triage", "extract", "describe", "aggregate", "stats",
         "all", "duplicates", "merge", "export", "mesh")
# Steps that "all" runs, in order.
PIPELINE = STEPS[:STEPS.index("stats")]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Health Graph pipeline steps.")
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("name", nargs="?",
                        help="merge: the condition or intervention to merge away")
    parser.add_argument("--into", help="merge: the condition or intervention to keep")
    parser.add_argument("--limit", type=int, default=50,
                        help="studies per source and intervention (ingest), "
                             "or items per run (triage, extract, describe)")
    parser.add_argument("--only", help="ingest only interventions whose name contains this")
    parser.add_argument("--top", type=int, metavar="N",
                        help="ingest: instead of searching for the seeded interventions, "
                             "store the N most cited recent strong studies on any topic")
    parser.add_argument("--days", type=int, default=steps.RECENT_DAYS,
                        help="ingest --top: how many days back counts as recent")
    parser.add_argument("--redo", action="store_true",
                        help="extract: also re-extract studies done by an older prompt version")
    parser.add_argument("--out", default="site",
                        help="export: folder to write the static site to")
    parser.add_argument("--details", action="store_true",
                        help="triage, extract, describe: start unfolded (press d to toggle)")
    args = parser.parse_args()
    if args.step == "merge" and not (args.name and args.into):
        parser.error('merge needs a name and --into, e.g. merge "Seizures" --into "Epilepsy"')

    with connect() as db:
        for step in PIPELINE if args.step == "all" else (args.step,):
            print(f"{step}: {json.dumps(_run(db, step, args), default=str)}", flush=True)


def _run(db, step: str, args) -> object:
    if step == "schema":
        return {"statements": apply_schema(db)}
    if step == "seed":
        return seed.apply(db)
    if step == "ingest":
        if args.top:
            return steps.ingest_top(db, args.top, args.days)
        return steps.ingest(db, args.limit, args.only)
    if step == "mesh":
        return steps.add_mesh(db)
    if step == "aggregate":
        return steps.aggregate(db)
    if step == "stats":
        return repo.counts(db)
    if step == "merge":
        return steps.merge(db, args.name, args.into)
    if step == "export":
        from pathlib import Path

        from api.export import export

        return export(db, Path(args.out))
    from extract.llm import Claude  # needs API credentials, so import only when used

    llm = Claude()
    if step == "extract":
        return steps.extract(db, llm, args.limit, args.details, args.redo)
    if step == "duplicates":
        return steps.duplicates(db, llm)
    run = {"triage": steps.triage, "describe": steps.describe}[step]
    return run(db, llm, args.limit, args.details)


if __name__ == "__main__":
    main()

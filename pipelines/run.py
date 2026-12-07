"""Command line entry point: python -m pipelines.run <step>."""

from __future__ import annotations

import argparse
import json
import time

from surrealdb.errors import TransportError

from db import repo
from db.client import apply_schema, connect
from ontology import seed
from pipelines import steps
from pipelines.progress import took

STEPS = ("schema", "seed", "ingest", "triage", "extract", "describe", "aggregate", "stats",
         "all", "duplicates", "merge", "export", "mesh")
# Steps that "all" runs, in order.
PIPELINE = ("schema", "seed", "ingest", "mesh", "triage", "extract", "describe", "aggregate")
# Steps that handle --limit items a run, and the counts that show a run got something
# done. "all" lifts the limit, so that each clears whatever is waiting under one
# status bar, and runs it again while it gets anything done, which gives studies
# the model declined a second try.
REPEATED = {"triage": ("relevant", "irrelevant"), "extract": ("studies",),
            "describe": ("described",)}
EVERYTHING = 1_000_000


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Health Graph pipeline steps.")
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("name", nargs="?",
                        help="merge: the condition or intervention to merge away")
    parser.add_argument("--into", help="merge: the condition or intervention to keep")
    parser.add_argument("--limit", type=int, default=50,
                        help="studies per source and intervention (ingest), "
                             "or items per run (triage, extract, describe; "
                             "all does every one that is waiting)")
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
        if args.step == "all":
            run_all(db, args)
        else:
            print(f"{args.step}: {json.dumps(_run(db, args.step, args), default=str)}",
                  flush=True)


def run_all(db, args) -> None:
    """Run the whole pipeline: ingest (the seeded interventions, or with --top the
    most cited recent studies), then triage, extract, describe and aggregate
    everything that is waiting."""
    unlimited = argparse.Namespace(**{**vars(args), "limit": EVERYTHING})
    started = time.monotonic()
    before = None
    away = False
    done: list[tuple[str, float, dict[str, int]]] = []
    try:
        for step in PIPELINE:
            if before is None and step != "schema":  # the tables exist from here on
                before = repo.counts(db)
            seconds, totals, runs = 0.0, {}, 0
            while True:
                step_started = time.monotonic()
                result = _run(db, step, unlimited if step in REPEATED else args)
                print(f"{step}: {json.dumps(result, default=str)}", flush=True)
                seconds += time.monotonic() - step_started
                _add(totals, result)
                runs += 1
                done[len(done) - (runs > 1):] = [(step, seconds, totals)]
                if not any(result.get(count) for count in REPEATED.get(step, ())):
                    break
    except TransportError:
        away = True  # the database is unreachable, so the summary can't count what it holds
        raise
    finally:
        # Also after an error or Ctrl-C, for the runs that finished.
        if done:
            after = repo.counts(db) if before is not None and not away else None
            print(summary(done, time.monotonic() - started, before, after), flush=True)


def _add(totals: dict[str, int], result: dict) -> None:
    """Add a run's counts to a step's totals. Ingest by intervention gives counts
    for each intervention, which are added together."""
    for key, value in result.items():
        if isinstance(value, dict):
            _add(totals, value)
        elif isinstance(value, int):
            totals[key] = totals.get(key, 0) + value


def _outcome(step: str, n: dict[str, int]) -> str:
    """What a step got done, in words."""
    def get(key: str) -> str:
        return f"{n.get(key, 0):,}"

    if step == "schema":
        return f"{get('statements')} statements applied"
    if step == "seed":
        return f"{get('interventions')} interventions and {get('conditions')} conditions seeded"
    if step == "ingest" and "candidates" in n:
        return (f"{get('stored')} studies stored, the most cited of {get('not_stored')} new "
                f"among {get('candidates')} found")
    if step == "ingest":
        return (f"{sum(n.values()):,} studies stored ("
                + ", ".join(f"{count:,} {search}" for search, count in n.items()) + ")")
    if step == "mesh":
        return f"{get('updated')} of {get('without_mesh')} studies without MeSH terms got them"
    if step == "triage":
        return f"{get('relevant')} relevant, {get('irrelevant')} irrelevant, {get('skipped')} skipped"
    if step == "extract":
        return (f"{get('claims')} claims from {get('studies')} studies, "
                f"{get('dropped')} claims dropped, {get('skipped')} studies skipped")
    if step == "describe":
        return f"{get('described')} terms described, {get('skipped')} skipped"
    if step == "aggregate":
        return (f"{get('links')} links, {get('conditions_removed')} unused conditions and "
                f"{get('interventions_removed')} unused interventions removed")
    return ", ".join(f"{count:,} {key}" for key, count in n.items())


def summary(done: list[tuple[str, float, dict[str, int]]], total: float,
            before: dict[str, int] | None, after: dict[str, int] | None) -> str:
    """How long each step took and what it got done, then what the database holds
    and how much of it this run added."""
    times = [took(seconds) for _, seconds, _ in done] + [took(total)]
    width = max(map(len, times))
    lines = ["", "Summary"]
    for (step, _, totals), time_taken in zip(done, times, strict=False):
        lines.append(f"  {step:<9} {time_taken:>{width}}  {_outcome(step, totals)}")
    lines.append(f"  {'total':<9} {times[-1]:>{width}}")
    if before and after:
        lines += ["", "Database"]
        for table, count in after.items():
            change = count - before[table]
            name = "studies" if table == "study" else table + "s"
            lines.append(f"  {name:<13} {count:>9,}" + (f"  {change:+,}" if change else ""))
    return "\n".join(lines)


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

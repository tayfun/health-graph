"""Citation counts for PubMed papers, from NIH's iCite API."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable

import httpx

from ingest.common import get, raw_dir

API = "https://icite.od.nih.gov/api/pubs"
BATCH = 200
PAUSE = 0.2
# Citation rates are kept on disk this long, so a second run need not ask again.
CACHE_DAYS = 14


def citations(http: httpx.Client, pmids: list[str]) -> dict[str, int]:
    """How many times each paper has been cited. Papers iCite doesn't know get 0."""
    counts = dict.fromkeys(pmids, 0)
    for start in range(0, len(pmids), BATCH):
        batch = pmids[start:start + BATCH]
        response = get(http, API, {"pmids": ",".join(batch), "fl": "pmid,citation_count"})
        time.sleep(PAUSE)
        for row in response.json().get("data", []):
            counts[str(row["pmid"])] = row.get("citation_count") or 0
    return counts


def rates(http: httpx.Client, pmids: list[str],
          progress: Callable[[int, int], None] | None = None) -> dict[str, float]:
    """Citations per year for each paper, which lets a paper from this year be
    compared with one from three years ago. Papers iCite doesn't know get 0.
    progress is called after each request with how many of the papers that had
    to be looked up are done, and how many there are."""
    path = raw_dir() / "icite" / "citations_per_year.json"
    fresh = path.exists() and time.time() - path.stat().st_mtime < CACHE_DAYS * 86400
    cache: dict[str, float] = json.loads(path.read_text()) if fresh else {}
    missing = [p for p in pmids if p not in cache]
    for start in range(0, len(missing), BATCH):
        batch = missing[start:start + BATCH]
        response = get(http, API, {"pmids": ",".join(batch), "fl": "pmid,citations_per_year"})
        time.sleep(PAUSE)
        cache |= dict.fromkeys(batch, 0.0)
        for row in response.json().get("data", []):
            cache[str(row["pmid"])] = row.get("citations_per_year") or 0.0
        if progress:
            progress(start + len(batch), len(missing))
    if missing:
        path.parent.mkdir(parents=True, exist_ok=True)
        if fresh:  # keep the file's age, so old entries still expire
            age = path.stat().st_mtime
            path.write_text(json.dumps(cache))
            os.utime(path, (age, age))
        else:
            path.write_text(json.dumps(cache))
    return {p: cache[p] for p in pmids}

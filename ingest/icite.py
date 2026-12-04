"""Citation counts for PubMed papers, from NIH's iCite API."""

from __future__ import annotations

import time

import httpx

from ingest.common import get

API = "https://icite.od.nih.gov/api/pubs"
BATCH = 200
PAUSE = 0.2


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

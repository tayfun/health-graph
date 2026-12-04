"""ClinicalTrials.gov ingester, using the v2 API."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx

from ingest.common import get, save_raw

API = "https://clinicaltrials.gov/api/v2/studies"

_OBSERVATIONAL = {
    "COHORT": "cohort",
    "CASE_CONTROL": "case_control",
    "CASE_ONLY": "case_report",
    "CROSS_SECTIONAL": "cross_sectional",
}


def fetch(http: httpx.Client, terms: list[str], limit: int) -> Iterator[dict[str, Any]]:
    """Trials whose interventions match any of the terms, saving each page unchanged."""
    query = " OR ".join(f'"{t}"' for t in terms)
    token, seen = None, 0
    while seen < limit:
        params = {"query.intr": query, "pageSize": min(100, limit - seen)}
        if token:
            params["pageToken"] = token
        response = get(http, API, params)
        page = response.json()
        studies = page.get("studies", [])
        if not studies:
            return
        first = studies[0]["protocolSection"]["identificationModule"]["nctId"]
        ref = save_raw("ctgov", f"{first}-{len(studies)}.json", response.text)
        for raw in studies:
            study = parse(raw)
            if study:
                yield {**study, "raw_ref": ref}
        seen += len(studies)
        token = page.get("nextPageToken")
        if not token:
            return


def parse(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Convert one trial record into a study record."""
    protocol = raw.get("protocolSection", {})
    ident = protocol.get("identificationModule", {})
    nct_id = ident.get("nctId")
    title = ident.get("officialTitle") or ident.get("briefTitle")
    if not nct_id or not title:
        return None
    status = protocol.get("statusModule", {})
    design = protocol.get("designModule", {})
    description = protocol.get("descriptionModule", {})

    parts = [description.get("briefSummary", "")]
    arms = protocol.get("armsInterventionsModule", {})
    names = [i.get("name") for i in arms.get("interventions", []) if i.get("name")]
    if names:
        parts.append("Interventions: " + "; ".join(names))
    conditions = protocol.get("conditionsModule", {}).get("conditions", [])
    if conditions:
        parts.append("Conditions: " + "; ".join(conditions))
    outcomes = protocol.get("outcomesModule", {}).get("primaryOutcomes", [])
    measures = [o.get("measure") for o in outcomes if o.get("measure")]
    if measures:
        parts.append("Primary outcomes: " + "; ".join(measures))

    return {
        "title": " ".join(title.split()),
        "abstract": "\n".join(p.strip() for p in parts if p and p.strip()) or None,
        "source": "ctgov",
        "url": f"https://clinicaltrials.gov/study/{nct_id}",
        "published_at": _date(status.get("studyFirstPostDateStruct", {}).get("date")),
        "nct_id": nct_id,
        "design": _design(design),
        "sample_size": design.get("enrollmentInfo", {}).get("count"),
        "registry_status": status.get("overallStatus"),
        "has_results": bool(raw.get("hasResults")),
    }


def _design(design: dict[str, Any]) -> str | None:
    info = design.get("designInfo", {})
    if design.get("studyType") == "INTERVENTIONAL":
        return "rct" if info.get("allocation") == "RANDOMIZED" else "other"
    if design.get("studyType") == "OBSERVATIONAL":
        return _OBSERVATIONAL.get(info.get("observationalModel"), "other")
    return None


def _date(text: str | None) -> datetime | None:
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None

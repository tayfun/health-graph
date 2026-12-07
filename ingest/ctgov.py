"""ClinicalTrials.gov ingester, using the v2 API."""

from __future__ import annotations

import json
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


def search(http: httpx.Client, terms: list[str], page_size: int = 100
           ) -> Iterator[tuple[list[dict[str, Any]], str]]:
    """Pages of trials that test any of the terms and have posted results, most
    recently updated first, each with a reference to its raw response."""
    query = " OR ".join(f'"{t}"' for t in terms)
    token = None
    while True:
        params = {"query.intr": query, "pageSize": page_size, "aggFilters": "results:with",
                  "sort": "LastUpdatePostDate:desc"}
        if token:
            params["pageToken"] = token
        page = get(http, API, params).json()
        studies = page.get("studies", [])
        if not studies:
            return
        first = studies[0]["protocolSection"]["identificationModule"]["nctId"]
        yield studies, save_raw("ctgov", f"{first}-{len(studies)}.json", json.dumps(page))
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
    results = results_text(raw.get("resultsSection", {}))
    if results:
        parts.append(results)
    else:
        outcomes = protocol.get("outcomesModule", {}).get("primaryOutcomes", [])
        measures = [o.get("measure") for o in outcomes if o.get("measure")]
        if measures:
            parts.append("Primary outcomes: " + "; ".join(measures))

    derived = raw.get("derivedSection", {})
    mesh = [{"code": m["id"], "name": m["term"], "major": True}
            for module in ("conditionBrowseModule", "interventionBrowseModule")
            for m in derived.get(module, {}).get("meshes", []) if m.get("id") and m.get("term")]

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
        "mesh": mesh or None,
    }


# Posted results can list dozens of outcomes; these keep the text to a readable size.
MAX_SECONDARY = 4
MAX_GROUPS = 6


def results_text(results: dict[str, Any]) -> str:
    """Posted results as plain lines, one per group and comparison, so they can be
    read and quoted like an abstract."""
    measures = results.get("outcomeMeasuresModule", {}).get("outcomeMeasures", [])
    primary = [m for m in measures if m.get("type") == "PRIMARY"]
    secondary = [m for m in measures if m.get("type") == "SECONDARY"][:MAX_SECONDARY]
    lines = []
    for measure in primary + secondary:
        if measure.get("reportingStatus", "POSTED") != "POSTED":
            continue
        kind = "Primary" if measure.get("type") == "PRIMARY" else "Secondary"
        head = f"{kind} outcome: {measure.get('title', '').strip()}"
        if measure.get("timeFrame"):
            head += f" ({measure['timeFrame'].strip()})"
        what = " ".join(filter(None, [(measure.get("paramType") or "").lower().replace("_", " "),
                                      measure.get("unitOfMeasure")]))
        lines.append(head + (f". Result as {what}:" if what else ":"))
        groups = {g["id"]: g.get("title", g["id"]).strip() for g in measure.get("groups", [])}
        counts = {c["groupId"]: c["value"] for d in measure.get("denoms", [])[:1]
                  for c in d.get("counts", [])}
        for cls in measure.get("classes", []):
            for cat in cls.get("categories", []):
                label = " / ".join(filter(None, [cls.get("title"), cat.get("title")]))
                for m in cat.get("measurements", [])[:MAX_GROUPS]:
                    value = m.get("value", "")
                    if m.get("lowerLimit") is not None and m.get("upperLimit") is not None:
                        value += f" ({m['lowerLimit']} to {m['upperLimit']})"
                    elif m.get("spread") is not None:
                        value += f" (spread {m['spread']})"
                    n = counts.get(m.get("groupId"))
                    lines.append(f"- {groups.get(m.get('groupId'), m.get('groupId'))}"
                                 f"{' (' + label + ')' if label else ''}: {value}"
                                 f"{f', {n} participants' if n else ''}")
        for analysis in measure.get("analyses", []):
            names = [groups.get(g, g) for g in analysis.get("groupIds", [])]
            parts = []
            if analysis.get("paramType") and analysis.get("paramValue") is not None:
                est = f"{analysis['paramType']} {analysis['paramValue']}"
                if analysis.get("ciLowerLimit") is not None and analysis.get("ciUpperLimit") is not None:
                    est += (f" ({analysis.get('ciPctValue', '95')}% CI "
                            f"{analysis['ciLowerLimit']} to {analysis['ciUpperLimit']})")
                parts.append(est)
            if analysis.get("pValue"):
                parts.append(f"p = {analysis['pValue']}")
            if parts:
                lines.append(f"- Comparison of {' vs '.join(names)}: {', '.join(parts)}")
    return "\n".join(lines)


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

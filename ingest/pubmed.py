"""PubMed ingester, using the NCBI E-utilities API."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx

from ingest.common import get, save_raw

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
TOOL = {"tool": "health-graph"}
# NCBI allows three requests per second without an API key.
PAUSE = 0.4
BATCH = 100

_DESIGN_BY_TYPE = {
    "Meta-Analysis": "meta_analysis",
    "Systematic Review": "systematic_review",
    "Randomized Controlled Trial": "rct",
    "Case Reports": "case_report",
}
_MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}


def build_query(terms: list[str]) -> str:
    """Title/abstract search for any of the terms, limited to papers with abstracts."""
    quoted = " OR ".join(f'"{t}"[tiab]' for t in terms)
    return f"({quoted}) AND hasabstract"


def search(http: httpx.Client, query: str, limit: int) -> list[str]:
    """PMIDs matching the query, most recent first."""
    response = get(http, f"{EUTILS}/esearch.fcgi", {
        **TOOL, "db": "pubmed", "term": query, "retmax": limit,
        "retmode": "json", "sort": "pub_date",
    })
    time.sleep(PAUSE)
    return response.json()["esearchresult"]["idlist"]


def fetch(http: httpx.Client, pmids: list[str]) -> Iterator[dict[str, Any]]:
    """Fetch and parse articles, saving each batch's XML unchanged."""
    for start in range(0, len(pmids), BATCH):
        batch = pmids[start:start + BATCH]
        response = get(http, f"{EUTILS}/efetch.fcgi", {
            **TOOL, "db": "pubmed", "id": ",".join(batch), "retmode": "xml",
        })
        time.sleep(PAUSE)
        ref = save_raw("pubmed", f"{batch[0]}-{batch[-1]}.xml", response.text)
        for study in parse(response.text):
            yield {**study, "raw_ref": ref}


def parse(xml: str) -> list[dict[str, Any]]:
    """Parse an efetch response into study records. Skips articles with no abstract."""
    studies = []
    for article in ET.fromstring(xml).iter("PubmedArticle"):
        study = _parse_article(article)
        if study:
            studies.append(study)
    return studies


def _text(node: ET.Element | None) -> str:
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def _parse_article(article: ET.Element) -> dict[str, Any] | None:
    citation = article.find("MedlineCitation")
    body = citation.find("Article") if citation is not None else None
    if body is None:
        return None
    title = _text(body.find("ArticleTitle"))
    parts = []
    for node in body.iterfind("Abstract/AbstractText"):
        text = _text(node)
        label = node.get("Label")
        parts.append(f"{label}: {text}" if label else text)
    abstract = "\n".join(p for p in parts if p)
    if not title or not abstract:
        return None

    ids = {n.get("IdType"): (n.text or "").strip()
           for n in article.iterfind("PubmedData/ArticleIdList/ArticleId")}
    pmid = _text(citation.find("PMID")) or ids.get("pubmed")
    types = [_text(n) for n in body.iterfind("PublicationTypeList/PublicationType")]
    mesh = {_text(n) for n in citation.iterfind("MeshHeadingList/MeshHeading/DescriptorName")}

    design = next((_DESIGN_BY_TYPE[t] for t in _DESIGN_BY_TYPE if t in types), None)
    if design is None and "Animals" in mesh and "Humans" not in mesh:
        design = "animal"

    return {
        "title": title,
        "abstract": abstract,
        "source": "pubmed",
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        "journal": _text(body.find("Journal/Title")) or None,
        "published_at": _published(article),
        "pmid": pmid,
        "pmcid": ids.get("pmc") or None,
        "doi": ids.get("doi") or None,
        "design": design,
        "is_preprint": "Preprint" in types,
        "is_retracted": "Retracted Publication" in types,
    }


def _published(article: ET.Element) -> datetime | None:
    """Earliest of the electronic and print dates. Missing month or day becomes 1."""
    dates = []
    for path in ("MedlineCitation/Article/ArticleDate",
                 "MedlineCitation/Article/Journal/JournalIssue/PubDate"):
        node = article.find(path)
        if node is None:
            continue
        year = _text(node.find("Year"))
        if not year.isdigit():
            continue
        month_text = _text(node.find("Month"))
        month = int(month_text) if month_text.isdigit() else _MONTHS.get(month_text[:3], 1)
        day_text = _text(node.find("Day"))
        day = int(day_text) if day_text.isdigit() else 1
        try:
            dates.append(datetime(int(year), month, day, tzinfo=UTC))
        except ValueError:
            dates.append(datetime(int(year), 1, 1, tzinfo=UTC))
    return min(dates) if dates else None

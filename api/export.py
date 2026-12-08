"""Export the site as static files, for hosting without a server (GitHub Pages).

The page normally asks the API for its data. The export asks the same API for
every answer the page can need and saves each one as a JSON file under data/,
so the files have exactly the shapes the page already reads. It also writes the
page with a marker that tells it to read those files instead of calling /api.

The page for each intervention, each condition and each pair is not asked for
one at a time: with thousands of them that took half an hour against the hosted
database. All the links and all the claims are read once and sorted into their
files here.

Two answers can't be saved one file per question, since they take free text:
the studies list (filtered and paged) and search. For those it saves the full
list once, and the page filters, pages and searches it in the browser.

Crawlers don't run the page's JavaScript, so the export also writes a plain HTML
page for each health problem and treatment, with a sitemap, robots.txt and
llms.txt (api/pages.py).
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from surrealdb import Surreal

from api import pages
from api.app import WEB, app, plain
from db import repo

# Tells the page to read data/*.json instead of calling /api.
MARKER = '<meta name="hg-data" content="static">'
# Replaced in the exported page by links to the plain lists.
STATIC_LINKS_SLOT = "<!-- hg-static-links -->"
# Where the exported site is published: its pages name their own full addresses.
SITE_URL = "https://tayfun.github.io/health-graph/"


def export(db: Surreal, out: Path, site: str | None = None) -> dict[str, int]:
    """Write the page and its data to out, replacing what was there. site is the
    address it will be published at (HG_SITE_URL, or the GitHub Pages address)."""
    site = (site or os.environ.get("HG_SITE_URL") or SITE_URL).rstrip("/") + "/"
    day = date.today().isoformat()
    if out.exists():
        shutil.rmtree(out)
    data = out / "data"
    app.state.db = db
    written = 0

    def save(name: str, value: Any) -> None:
        nonlocal written
        path = data / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
        written += 1

    with TestClient(app) as client:
        def get(path: str, **params: Any) -> Any:
            response = client.get(path, params=params)
            response.raise_for_status()
            return response.json()

        for name in ("terms", "stats", "counts", "links"):
            save(name, get(f"/api/{name}"))
        counts, stats = get("/api/counts"), get("/api/stats")
        save("links-emerging", get("/api/links", emerging=True))

    # What /api/{table}/{key} answers: the record with its links.
    links = plain(repo.every_link(db))
    records: dict[str, list[tuple[dict[str, Any], list[Any]]]] = {}
    for table in ("intervention", "condition"):
        mine: dict[str, list[Any]] = {}
        for link in links:
            mine.setdefault(link[table], []).append(link)
        records[table] = [(record, mine.get(record["id"], []))
                          for record in plain(repo.every_record(db, table))]
        for record, its in records[table]:
            save(f"{table}/{record['id']}", {**record, "links": its})
    # What /api/claims/{intervention}/{condition} answers, for every pair with a
    # claim, and an empty list for a link that has lost its claims.
    pairs: dict[tuple[str, str], list[Any]] = {
        (link["intervention"], link["condition"]): [] for link in links}
    for claim in plain(repo.every_claim(db)):
        pairs.setdefault((claim["in"], claim["out"]), []).append(claim)
    for (intervention, condition), claims in pairs.items():
        save(f"claims/{intervention}/{condition}", claims)
    every = plain(repo.studies_with_findings(db))

    save("studies", {"designs": sorted({s.get("design") or "unknown" for s in every}),
                     "studies": every})
    save("search", plain(repo.search_index(db)))

    # A plain page for each health problem and treatment that has a finding, and
    # a list of them, most-studied first.
    def write(name: str, text: str) -> None:
        nonlocal written
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        written += 1

    urls, tops = [site], {}
    for table, folder in pages.FOLDERS.items():
        count = counts[table]
        found = sorted(((record, its) for record, its in records[table] if its),
                       key=lambda pair: (-count.get(pair[0]["id"], {}).get("studies", 0),
                                         pair[0]["name"]))
        for record, its in found:
            count.setdefault(record["id"], {"findings": len(its), "studies": 0})
            write(f"{table}/{record['id']}/index.html",
                  pages.entity_page(table, record, its, pairs, site, day))
        rows = [record for record, _ in found]
        write(f"{folder}/index.html", pages.index_page(table, rows, count, site))
        urls += [f"{site}{folder}/", *(f"{site}{table}/{row['id']}/" for row in rows)]
        tops[table] = rows[:150]
    write("sitemap.xml", pages.sitemap(urls, day))
    write("robots.txt", pages.robots(site))
    write("llms.txt", pages.llms(site, tops, counts, {**stats, "studies": counts["studies"]}))

    page = (WEB / "index.html").read_text(encoding="utf-8")
    page = page.replace("<head>", f"<head>\n{MARKER}\n{pages.head(site)}", 1)
    write("index.html", page.replace(STATIC_LINKS_SLOT, pages.STATIC_LINKS, 1))
    shutil.copy(WEB / "og.png", out / "og.png")
    # GitHub Pages would otherwise run the files through Jekyll.
    (out / ".nojekyll").write_text("")
    return {"files": written, "pages": len(urls), "studies": len(every)}

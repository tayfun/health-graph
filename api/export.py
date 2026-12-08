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
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from surrealdb import Surreal

from api.app import WEB, app, plain
from db import repo

# Tells the page to read data/*.json instead of calling /api.
MARKER = '<meta name="hg-data" content="static">'


def export(db: Surreal, out: Path) -> dict[str, int]:
    """Write the page and its data to out, replacing what was there."""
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
        save("links-emerging", get("/api/links", emerging=True))

    # What /api/{table}/{key} answers: the record with its links.
    links = plain(repo.every_link(db))
    for table in ("intervention", "condition"):
        mine: dict[str, list[Any]] = {}
        for link in links:
            mine.setdefault(link[table], []).append(link)
        for record in plain(repo.every_record(db, table)):
            save(f"{table}/{record['id']}", {**record, "links": mine.get(record["id"], [])})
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

    page = (WEB / "index.html").read_text(encoding="utf-8")
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(page.replace("<head>", f"<head>\n{MARKER}", 1),
                                    encoding="utf-8")
    # GitHub Pages would otherwise run the files through Jekyll.
    (out / ".nojekyll").write_text("")
    return {"files": written + 1, "studies": len(every)}

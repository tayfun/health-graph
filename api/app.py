"""Read-only HTTP API and the search page."""

from __future__ import annotations

import threading
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from surrealdb import RecordID
from surrealdb.errors import NotAllowedError

from db import repo
from db.client import connect

WEB = Path(__file__).resolve().parent.parent / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.lock = threading.Lock()
    if hasattr(app.state, "db"):  # tests supply their own connection
        yield
        return
    app.state.reconnect = lambda: _open(app)
    _open(app)
    try:
        yield
    finally:
        app.state.connection.close()


def _open(app: FastAPI) -> None:
    """Open a fresh, signed-in connection, closing any previous one."""
    old = getattr(app.state, "connection", None)
    if old is not None:
        old.close()
    stack = ExitStack()
    app.state.db = stack.enter_context(connect())
    app.state.connection = stack


app = FastAPI(title="Health Graph", lifespan=lifespan)


def plain(value: Any) -> Any:
    """Convert database values into JSON-friendly ones."""
    if isinstance(value, RecordID):
        return str(value.id) if not isinstance(value.id, list) else [plain(v) for v in value.id]
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def query(request: Request, fn, *args) -> Any:
    # The connection is shared, so calls are serialised.
    state = request.app.state
    with state.lock:
        try:
            return fn(state.db, *args)
        except NotAllowedError:
            # A hosted database can end the signed-in session of a long-lived
            # connection, which then runs as anonymous. Sign in again once.
            if not hasattr(state, "reconnect"):
                raise
            state.reconnect()
            return fn(state.db, *args)


@app.get("/api/stats")
def stats(request: Request):
    return query(request, repo.counts)


@app.get("/api/terms")
def terms(request: Request):
    """Every intervention and condition, for browsing."""
    return plain({table: query(request, repo.list_entities, table)
                  for table in ("intervention", "condition")})


@app.get("/api/search")
def search(request: Request, q: str = Query(min_length=2, max_length=100)):
    return plain(query(request, repo.search, q))


@app.get("/api/links")
def links(request: Request, emerging: bool = False):
    return plain(query(request, repo.emerging_links if emerging else repo.all_links))


@app.get("/api/studies")
def studies(request: Request, page: int = Query(1, ge=1),
            per_page: int = Query(25, ge=1, le=100), q: str = Query("", max_length=100),
            design: str = Query("", max_length=40)):
    """One page of the studies that gave a finding, newest first, filtered by
    words in the title and by design."""
    return plain(query(request, repo.studies_page, page, per_page, q, design))


@app.get("/api/counts")
def counts(request: Request):
    """Findings and studies per intervention and condition, for lists and tiles."""
    return query(request, repo.term_counts)


@app.get("/api/{table}/{key}")
def entity(request: Request, table: str, key: str):
    if table not in ("intervention", "condition"):
        raise HTTPException(404)
    rid = RecordID(table, key)
    record = query(request, repo.get_record, rid)
    if record is None:
        raise HTTPException(404, f"No such {table}")
    return plain({**record, "links": query(request, repo.links_for, rid)})


@app.get("/api/claims/{intervention}/{condition}")
def claims(request: Request, intervention: str, condition: str):
    rows = query(request, repo.claims_for_pair,
                 RecordID("intervention", intervention), RecordID("condition", condition))
    return plain(rows)


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")

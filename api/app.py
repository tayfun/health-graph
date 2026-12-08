"""Read-only HTTP API and the search page."""

from __future__ import annotations

import os
import threading
import time
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from surrealdb import RecordID
from surrealdb.errors import NotAllowedError, SurrealError

from db import repo
from db.client import connect

WEB = Path(__file__).resolve().parent.parent / "web"

# How long an answer from the database is kept and served again. The data only
# changes when the pipeline runs, and a hosted database can take seconds to answer.
CACHE_SECONDS = float(os.environ.get("HG_API_CACHE_SECONDS", "300"))
CACHE_ENTRIES = 2000
_refreshing: set[tuple[str, str]] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.lock = threading.Lock()
    app.state.cache = {}
    if hasattr(app.state, "db"):  # tests supply their own connection
        yield
        return
    app.state.reconnect = lambda: _open(app)
    _open(app)
    stop = threading.Event()
    if CACHE_SECONDS > 0:
        threading.Thread(target=_keep_warm, args=(app, stop), daemon=True).start()
    try:
        yield
    finally:
        stop.set()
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


def _keep_warm(app: FastAPI, stop: threading.Event) -> None:
    """Ask the database for what the main pages need: at the start, so the first
    visitor doesn't wait for it, and again shortly before the answers would be
    dropped, for as long as somebody is using the site."""
    state = app.state
    state.asked_at = time.monotonic()
    while True:
        if time.monotonic() - state.asked_at < CACHE_SECONDS:
            for fn, *args in ((repo.counts,), (repo.list_entities, "intervention"),
                              (repo.list_entities, "condition"), (repo.emerging_links,),
                              (repo.term_counts,), (repo.all_links,),
                              (repo.studies_with_findings,)):
                try:
                    _query(state, fn, *args, fresh=True)
                except (SurrealError, OSError) as error:
                    # The request that needs it will ask again.
                    print(f"could not load {fn.__name__} ahead of time: {error}", flush=True)
                    break
        if stop.wait(CACHE_SECONDS * 0.8):
            return


def query(request: Request, fn, *args) -> Any:
    request.app.state.asked_at = time.monotonic()
    return _query(request.app.state, fn, *args)


def _refresh(state: Any, key: tuple[str, str], fn, *args) -> None:
    try:
        _query(state, fn, *args, fresh=True)
    except (SurrealError, OSError) as error:
        print(f"could not refresh {fn.__name__}: {error}", flush=True)
    finally:
        _refreshing.discard(key)


def _query(state: Any, fn, *args, fresh: bool = False) -> Any:
    """Run a repo function, or return its last answer unless a fresh one is wanted.
    An answer older than CACHE_SECONDS is still returned at once, and replaced
    behind the scenes for the next request. Callers must not change what they get
    back."""
    key = (fn.__name__, repr(args))
    hit = state.cache.get(key)
    if hit and not fresh and CACHE_SECONDS > 0:
        if hit[0] <= time.monotonic() and key not in _refreshing:
            _refreshing.add(key)
            threading.Thread(target=_refresh, args=(state, key, fn, *args), daemon=True).start()
        return hit[1]
    # The connection is shared, so calls are serialised.
    with state.lock:
        hit = state.cache.get(key)  # another request may have just fetched it
        if hit and hit[0] > time.monotonic() and not fresh:
            return hit[1]
        try:
            value = fn(state.db, *args)
        except NotAllowedError:
            # A hosted database can end the signed-in session of a long-lived
            # connection, which then runs as anonymous. Sign in again once.
            if not hasattr(state, "reconnect"):
                raise
            state.reconnect()
            value = fn(state.db, *args)
        if len(state.cache) >= CACHE_ENTRIES:
            state.cache.clear()
        state.cache[key] = (time.monotonic() + CACHE_SECONDS, value)
        return value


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
    every = query(request, repo.studies_with_findings)
    return plain(repo.page_of_studies(every, page, per_page, q, design))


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

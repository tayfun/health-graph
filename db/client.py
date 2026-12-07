"""Connection handling. All database access goes through this package."""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from surrealdb import Surreal
from surrealdb.errors import ConnectionUnavailableError, TransportTimeoutError

SCHEMA_PATH = Path(__file__).with_name("schema.surql")

DEFAULT_URL = "file://data/health-graph.db"
DEFAULT_NAMESPACE = "health_graph"
DEFAULT_DATABASE = "main"

# After the connection drops, how long to wait before each new try. A hosted instance
# that restarts is away for a few minutes, so the waits add up to about eight.
RETRY_WAITS = (5, 10, 20, 40, 80, 120, 120, 120)
_retrying = threading.local()


def retry[T](run: Callable[[], T]) -> T:
    """Run something again if a hosted database drops the connection under it, or
    is still away when the connection tries to reopen. The request that was under
    way may or may not have been applied, so only use this for work that is safe
    to do twice. Inside another retry it does nothing, and leaves the waiting to
    the outer one."""
    if getattr(_retrying, "active", False):
        return run()
    _retrying.active = True
    try:
        for wait in (*RETRY_WAITS, None):
            try:
                return run()
            except (ConnectionUnavailableError, TransportTimeoutError) as error:
                if wait is None:
                    raise
                print(f"database connection lost ({error}); trying again in {wait} s",
                      file=sys.stderr, flush=True)
                time.sleep(wait)
    finally:
        _retrying.active = False
    raise AssertionError("unreachable")


@contextmanager
def connect(url: str | None = None) -> Iterator[Surreal]:
    """Open a connection using the HG_DB_* environment variables.

    HG_DB_URL        mem://, file://path or wss://host/rpc (default: local file)
    HG_DB_NAMESPACE  default health_graph
    HG_DB_DATABASE   default main
    HG_DB_TOKEN      bearer token, or
    HG_DB_USER / HG_DB_PASS  database user credentials
    """
    url = url or os.environ.get("HG_DB_URL", DEFAULT_URL)
    if url.startswith("file://"):
        Path(url.removeprefix("file://")).parent.mkdir(parents=True, exist_ok=True)
    namespace = os.environ.get("HG_DB_NAMESPACE", DEFAULT_NAMESPACE)
    database = os.environ.get("HG_DB_DATABASE", DEFAULT_DATABASE)
    token = os.environ.get("HG_DB_TOKEN")
    user = os.environ.get("HG_DB_USER")
    auth = token or None
    if user and not token:
        auth = {"namespace": namespace, "database": database, "username": user,
                "password": os.environ.get("HG_DB_PASS", "")}
    # Given as auth, rather than by calling signin, the connection signs in again
    # by itself after it reconnects and before its token expires. A signin call is
    # replayed with the token it got, which a long run outlives: the connection
    # then comes back signed out.
    with Surreal(url, auth=auth) as db:
        db.use(namespace, database)
        yield db


def apply_schema(db: Surreal) -> int:
    """Apply db/schema.surql. Safe to re-run. Returns the statement count."""
    return len(retry(lambda: db.query(SCHEMA_PATH.read_text()).execute()))

"""Connection handling. All database access goes through this package."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from surrealdb import Surreal
from surrealdb.errors import ConnectionUnavailableError

SCHEMA_PATH = Path(__file__).with_name("schema.surql")

DEFAULT_URL = "file://data/health-graph.db"
DEFAULT_NAMESPACE = "health_graph"
DEFAULT_DATABASE = "main"

# How many times to run something again after the connection drops, and the wait
# before the first; each later wait is twice the one before.
RETRIES = 5
RETRY_PAUSE = 2.0


def retry[T](run: Callable[[], T]) -> T:
    """Run something again if a hosted database drops the connection under it. The
    connection reopens itself on the next request, but the request that was under
    way is lost and may or may not have been applied, so only use this for work
    that is safe to do twice."""
    for attempt in range(RETRIES + 1):
        try:
            return run()
        except ConnectionUnavailableError as error:
            if attempt == RETRIES:
                raise
            pause = RETRY_PAUSE * 2 ** attempt
            print(f"database connection lost ({error}); trying again in {pause:.0f} s",
                  file=sys.stderr, flush=True)
            time.sleep(pause)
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
    with Surreal(url) as db:
        token = os.environ.get("HG_DB_TOKEN")
        user = os.environ.get("HG_DB_USER")
        if token:
            db.authenticate(token)
        elif user:
            db.signin(
                {
                    "namespace": namespace,
                    "database": database,
                    "username": user,
                    "password": os.environ.get("HG_DB_PASS", ""),
                }
            )
        db.use(namespace, database)
        yield db


def apply_schema(db: Surreal) -> int:
    """Apply db/schema.surql. Safe to re-run. Returns the statement count."""
    return len(retry(lambda: db.query(SCHEMA_PATH.read_text()).execute()))

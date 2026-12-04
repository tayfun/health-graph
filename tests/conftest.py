import pytest
from surrealdb import Surreal

from db.client import apply_schema


@pytest.fixture
def db():
    with Surreal("mem://") as conn:
        conn.use("test", "test")
        apply_schema(conn)
        yield conn

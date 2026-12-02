"""Shared test helpers."""

import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool

from agent_orchestration.db.migrate import migrate
from agent_orchestration.events import Event, EventType

T0 = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
RUN_ID = UUID("00000000-0000-4000-8000-000000000001")


@pytest.fixture
def make_event() -> Callable[..., Event]:
    """Build an Event with sensible defaults; override any field by keyword.

    `after_ms` sets the timestamp relative to a fixed start time, so tests are deterministic.
    """

    def _make(seq: int = 0, *, after_ms: int = 0, **overrides: Any) -> Event:
        fields: dict[str, Any] = {
            "run_id": RUN_ID,
            "seq": seq,
            "ts": T0 + timedelta(milliseconds=after_ms),
            "agent": "supervisor",
            "type": EventType.MESSAGE,
            "text": f"step {seq}",
        }
        fields.update(overrides)
        return Event(**fields)

    return _make


DEFAULT_TEST_URL = "postgresql://agents:agents-dev-only@localhost:5435/agents_test"


@pytest.fixture(scope="session")
def test_database_url() -> Iterator[str]:
    """Create `agents_test` if needed, migrate it once per session, and yield its URL.

    `db` tests use it. They skip (not fail) when Postgres is unreachable, so a plain
    `pytest` works on a laptop without Docker running; CI starts a Postgres service.
    """
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_URL)
    name = conninfo_to_dict(url)["dbname"]
    admin_url = make_conninfo(url, dbname="agents")  # maintenance DB used to CREATE DATABASE
    try:
        # CREATE DATABASE cannot run inside a transaction, hence autocommit.
        with psycopg.connect(admin_url, autocommit=True, connect_timeout=2) as admin:
            exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
            if exists.fetchone() is None:
                admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(str(name))))
        with psycopg.connect(url, connect_timeout=2) as conn:
            migrate(conn)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not reachable for db tests ({exc}); run `docker compose up -d`")
    yield url


@pytest.fixture
def pg_pool(test_database_url: str) -> Iterator[ConnectionPool[Any]]:
    with ConnectionPool(test_database_url, min_size=1, max_size=3, timeout=5) as pool:
        yield pool

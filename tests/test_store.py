"""The event store contract, run against the in-memory store and (marked `db`) Postgres.

One test body for both: that is the point of a Protocol seam. The Postgres variants skip
when `TEST_DATABASE_URL` is unreachable (see conftest.py).
"""

import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from psycopg_pool import ConnectionPool

from agent_orchestration.audit import GENESIS, verify_chain
from agent_orchestration.events import Event, EventType, TokenUsage
from agent_orchestration.recorder import Recorder
from agent_orchestration.retention import purge_older_than
from agent_orchestration.store import (
    EventStore,
    MemoryEventStore,
    PostgresEventStore,
    StoreSink,
    is_pause_or_end,
)


@pytest.fixture(
    params=["memory", pytest.param("postgres", marks=pytest.mark.db)],
)
def store(request: pytest.FixtureRequest) -> Iterator[EventStore]:
    if request.param == "memory":
        yield MemoryEventStore()
        return
    pool: ConnectionPool[Any] = request.getfixturevalue("pg_pool")
    pg = PostgresEventStore(pool)
    created: list[UUID] = []
    # Tests create runs through `recorder_for`, which records ids here for cleanup.
    request.node.created_runs = created
    yield pg
    for run_id in created:
        pg.delete_run(run_id)


@pytest.fixture
def recorder_for(
    store: EventStore, request: pytest.FixtureRequest
) -> Callable[[], tuple[Recorder, UUID]]:
    def make() -> tuple[Recorder, UUID]:
        run_id = uuid4()
        getattr(request.node, "created_runs", []).append(run_id)
        return Recorder(run_id=run_id, sinks=[StoreSink(store)]), run_id

    return make


def emit_some(rec: Recorder) -> None:
    started = rec.emit(agent="user", type=EventType.RUN_STARTED, text="task", payload={"n": 1.5})
    rec.emit(
        agent="supervisor",
        type=EventType.MODEL_CALL,
        text="call",
        parent_id=started.event_id,
        payload={"stop_reason": "end_turn", "nested": {"a": [1, 2, "x"]}},
        model="claude-haiku-5-5",
        usage=TokenUsage(input_tokens=10, output_tokens=5),
        cost_usd=Decimal("0.0010"),
        latency_ms=12,
    )
    rec.emit(agent="system", type=EventType.RUN_FINISHED, text="done", payload={"status": "x"})


def test_events_round_trip_exactly(
    store: EventStore, recorder_for: Callable[[], tuple[Recorder, UUID]]
) -> None:
    rec, run_id = recorder_for()
    emit_some(rec)

    stored = store.events(run_id)

    assert stored == rec.events  # every field, including Decimal scale and usage
    assert [e.seq for e in stored] == [0, 1, 2]


def test_after_seq_returns_only_later_events(
    store: EventStore, recorder_for: Callable[[], tuple[Recorder, UUID]]
) -> None:
    rec, run_id = recorder_for()
    emit_some(rec)

    assert [e.seq for e in store.events(run_id, 0)] == [1, 2]
    assert store.events(run_id, 2) == []
    assert store.events(uuid4()) == []


def test_chain_stored_with_events_verifies(
    store: EventStore, recorder_for: Callable[[], tuple[Recorder, UUID]]
) -> None:
    rec, run_id = recorder_for()
    emit_some(rec)

    entries = store.entries(run_id)

    assert entries[0].prev_hash == GENESIS
    assert verify_chain(entries)  # recomputed from what came back out of storage
    assert store.last_hash(run_id) == entries[-1].hash
    assert store.last_hash(uuid4()) == GENESIS


def test_resumed_recorder_continues_the_chain(
    store: EventStore, recorder_for: Callable[[], tuple[Recorder, UUID]]
) -> None:
    rec, run_id = recorder_for()
    emit_some(rec)

    resumed = Recorder.from_events(
        run_id, store.events(run_id), sinks=[StoreSink(store, store.last_hash(run_id))]
    )
    resumed.emit(agent="human", type=EventType.APPROVAL, text="later", payload={})

    entries = store.entries(run_id)
    assert [e.event.seq for e in entries] == [0, 1, 2, 3]
    assert verify_chain(entries)


def test_appending_the_same_seq_twice_fails(
    store: EventStore, recorder_for: Callable[[], tuple[Recorder, UUID]]
) -> None:
    rec, run_id = recorder_for()
    emit_some(rec)
    first = store.events(run_id)[0]

    with pytest.raises(Exception):  # noqa: B017 - ValueError in memory, a psycopg error in SQL
        store.append(first.model_copy(update={"event_id": uuid4()}), GENESIS, GENESIS)


def test_runs_and_delete_run(
    store: EventStore, recorder_for: Callable[[], tuple[Recorder, UUID]]
) -> None:
    rec_a, run_a = recorder_for()
    rec_b, run_b = recorder_for()
    emit_some(rec_a)
    emit_some(rec_b)

    assert {run_a, run_b} <= {r.run_id for r in store.runs()}
    store.delete_run(run_a)

    assert store.events(run_a) == []
    assert len(store.events(run_b)) == 3  # another run's chain is untouched
    assert verify_chain(store.entries(run_b))


def test_purge_older_than_deletes_whole_old_runs_only(
    store: EventStore, recorder_for: Callable[[], tuple[Recorder, UUID]]
) -> None:
    rec, run_id = recorder_for()
    emit_some(rec)
    future = datetime.now(UTC) + timedelta(days=40)

    assert run_id not in purge_older_than(store, 30)  # a fresh run is not old
    assert run_id in purge_older_than(store, 30, dry_run=True, now=future)
    assert len(store.events(run_id)) == 3  # a dry run deletes nothing
    assert run_id in purge_older_than(store, 30, now=future)
    assert store.events(run_id) == []


def test_purge_rejects_zero_days(store: EventStore) -> None:
    with pytest.raises(ValueError):
        purge_older_than(store, 0)


def test_is_pause_or_end(make_event: Callable[..., Event]) -> None:
    assert is_pause_or_end(make_event(type=EventType.RUN_FINISHED))
    assert is_pause_or_end(make_event(type=EventType.APPROVAL, payload={"status": "requested"}))
    assert not is_pause_or_end(make_event(type=EventType.APPROVAL, payload={"status": "approved"}))
    assert not is_pause_or_end(make_event(type=EventType.MODEL_CALL))


@pytest.mark.db
def test_migrate_is_idempotent(test_database_url: str) -> None:
    import psycopg

    from agent_orchestration.db.migrate import migrate

    with psycopg.connect(test_database_url) as conn:
        assert migrate(conn) == []  # the session fixture already applied everything


@pytest.mark.db
def test_app_role_with_insert_select_cannot_update_or_delete(
    test_database_url: str, pg_pool: ConnectionPool[Any]
) -> None:
    """The grants in migrations/0001_events.sql make the log append-only in the database."""
    import psycopg
    from psycopg.conninfo import make_conninfo

    role = "append_only_test_role"
    with pg_pool.connection() as admin:
        admin.execute(f"DROP ROLE IF EXISTS {role}")
        admin.execute(f"CREATE ROLE {role} LOGIN PASSWORD 'pw'")
        admin.execute(f"GRANT SELECT, INSERT ON events TO {role}")
    run_id = uuid4()
    try:
        url = make_conninfo(test_database_url, user=role, password="pw")
        with ConnectionPool(url, min_size=1, max_size=1) as app_pool:
            app_store = PostgresEventStore(app_pool)
            Recorder(run_id=run_id, sinks=[StoreSink(app_store)]).emit(
                agent="user", type=EventType.RUN_STARTED, text="t"
            )
            assert len(app_store.events(run_id)) == 1  # insert and select work
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app_store.delete_run(run_id)
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                app_pool.connection() as conn,
            ):
                conn.execute("UPDATE events SET text = 'rewritten' WHERE run_id = %s", (run_id,))
    finally:
        PostgresEventStore(pg_pool).delete_run(run_id)
        with pg_pool.connection() as admin:
            admin.execute(f"DROP OWNED BY {role}")
            admin.execute(f"DROP ROLE {role}")


@pytest.mark.db
def test_api_run_against_postgres(pg_pool: ConnectionPool[Any]) -> None:
    """The same API flow as the in-memory tests, with rows really going through Postgres."""
    from starlette.testclient import TestClient
    from test_api import PRESET, happy_script, make_settings
    from test_orchestrator import REGISTRY

    from agent_orchestration.api import create_app
    from agent_orchestration.fakes import ScriptedClient

    pg = PostgresEventStore(pg_pool)
    app = create_app(
        make_settings(),
        store=pg,
        client_factory=lambda: ScriptedClient(happy_script()),
        registry_factory=lambda: REGISTRY,
    )
    with TestClient(app) as client:
        run_id = UUID(client.post("/runs", json=PRESET).json()["run_id"])
        try:
            deadline = time.monotonic() + 10
            while client.get(f"/runs/{run_id}").json()["status"] in ("new", "running"):
                assert time.monotonic() < deadline
                time.sleep(0.02)
            request_id = client.get(f"/runs/{run_id}").json()["pending_approval_id"]
            ok = client.post(
                f"/runs/{run_id}/approvals/{request_id}",
                json={"approved": True},
                headers={"Authorization": "Bearer admin-token-for-tests"},
            )

            assert ok.status_code == 200
            assert verify_chain(pg.entries(run_id))  # whole chain, across the resume
        finally:
            pg.delete_run(run_id)

"""Where run history lives (ADR 0005): an append-only event store with a per-run hash chain.

`EventStore` is the seam. `MemoryEventStore` backs tests and a first local try;
`PostgresEventStore` is the real one. `StoreSink` plugs a store into the recorder as one more
`EventSink`, computing each event's chain hash on the way in, so the database holds the same
audit chain the in-memory `AuditChainSink` would have built.

All store methods are synchronous. The API calls them from worker threads or via
`asyncio.to_thread`, so a slow query never blocks the event loop that serves SSE.
"""

import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from agent_orchestration.audit import GENESIS, AuditEntry, chain_hash
from agent_orchestration.events import Event, EventType


@dataclass(frozen=True)
class RunInfo:
    """One stored run: its id and when it started (the ts of its first event)."""

    run_id: UUID
    started_at: datetime


class EventStore(Protocol):
    def append(self, event: Event, prev_hash: str, hash: str) -> None:
        """Add one event. Never updates or replaces: appending the same (run, seq) fails."""
        ...

    def events(self, run_id: UUID, after_seq: int = -1) -> list[Event]:
        """The run's events with seq > after_seq, in seq order. -1 means all of them."""
        ...

    def entries(self, run_id: UUID) -> list[AuditEntry]:
        """The run's events with their chain hashes, for `audit.verify_chain`."""
        ...

    def last_hash(self, run_id: UUID) -> str:
        """The hash of the run's newest event, or GENESIS for a run with none."""
        ...

    def runs(self) -> list[RunInfo]:
        """Every stored run."""
        ...

    def delete_run(self, run_id: UUID) -> None:
        """Erase a whole run (retention or an Art. 17 request). Needs the retention role."""
        ...


class MemoryEventStore:
    """A dict of lists behind a lock. Same contract as Postgres, minus durability."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: dict[UUID, list[AuditEntry]] = {}

    def append(self, event: Event, prev_hash: str, hash: str) -> None:
        with self._lock:
            rows = self._runs.setdefault(event.run_id, [])
            if any(r.event.seq == event.seq for r in rows):
                raise ValueError(f"event {event.run_id}/{event.seq} already stored")
            rows.append(AuditEntry(event, prev_hash, hash))

    def events(self, run_id: UUID, after_seq: int = -1) -> list[Event]:
        return [e.event for e in self.entries(run_id) if e.event.seq > after_seq]

    def entries(self, run_id: UUID) -> list[AuditEntry]:
        with self._lock:
            return sorted(self._runs.get(run_id, []), key=lambda r: r.event.seq)

    def last_hash(self, run_id: UUID) -> str:
        rows = self.entries(run_id)
        return rows[-1].hash if rows else GENESIS

    def runs(self) -> list[RunInfo]:
        with self._lock:
            return [
                RunInfo(run_id, min(r.event.ts for r in rows))
                for run_id, rows in self._runs.items()
                if rows
            ]

    def delete_run(self, run_id: UUID) -> None:
        with self._lock:
            self._runs.pop(run_id, None)


_COLUMNS = (
    "run_id, seq, event_id, parent_id, ts, agent, type, text, payload, model, usage, "
    "cost_usd, latency_ms, prev_hash, hash"
)


def _entry(row: tuple[Any, ...]) -> AuditEntry:
    (run_id, seq, event_id, parent_id, ts, agent, type_, text, payload) = row[:9]
    model, usage, cost_usd, latency_ms, prev_hash, hash_ = row[9:]
    event = Event.model_validate(
        {
            "run_id": run_id,
            "seq": seq,
            "event_id": event_id,
            "parent_id": parent_id,
            "ts": ts,
            "agent": agent,
            "type": type_,
            "text": text,
            "payload": payload,
            "model": model,
            "usage": usage,
            "cost_usd": cost_usd,
            "latency_ms": latency_ms,
        }
    )
    return AuditEntry(event, prev_hash, hash_)


class PostgresEventStore:
    """Raw SQL over a psycopg 3 connection pool (ADR 0005). Rows are INSERT and SELECT only."""

    def __init__(self, pool: ConnectionPool[Any]) -> None:
        self._pool = pool

    def append(self, event: Event, prev_hash: str, hash: str) -> None:
        # `with pool.connection()` commits on a clean exit and rolls back on an error.
        with self._pool.connection() as conn:
            conn.execute(
                f"INSERT INTO events ({_COLUMNS}) VALUES "
                "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    event.run_id,
                    event.seq,
                    event.event_id,
                    event.parent_id,
                    event.ts,
                    event.agent,
                    event.type.value,
                    event.text,
                    Jsonb(event.payload),
                    event.model,
                    Jsonb(event.usage.model_dump()) if event.usage else None,
                    event.cost_usd,
                    event.latency_ms,
                    prev_hash,
                    hash,
                ),
            )

    def _rows(self, run_id: UUID, after_seq: int) -> list[AuditEntry]:
        with self._pool.connection() as conn:
            cur = conn.execute(
                f"SELECT {_COLUMNS} FROM events WHERE run_id = %s AND seq > %s ORDER BY seq",
                (run_id, after_seq),
            )
            return [_entry(row) for row in cur.fetchall()]

    def events(self, run_id: UUID, after_seq: int = -1) -> list[Event]:
        return [e.event for e in self._rows(run_id, after_seq)]

    def entries(self, run_id: UUID) -> list[AuditEntry]:
        return self._rows(run_id, -1)

    def last_hash(self, run_id: UUID) -> str:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT hash FROM events WHERE run_id = %s ORDER BY seq DESC LIMIT 1", (run_id,)
            ).fetchone()
        return str(row[0]) if row else GENESIS

    def runs(self) -> list[RunInfo]:
        with self._pool.connection() as conn:
            cur = conn.execute("SELECT run_id, min(ts) FROM events GROUP BY run_id")
            return [RunInfo(run_id, started) for run_id, started in cur.fetchall()]

    def delete_run(self, run_id: UUID) -> None:
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM events WHERE run_id = %s", (run_id,))


class StoreSink:
    """An `EventSink` that appends each event to a store, extending the run's hash chain.

    One sink per recorder, because it remembers the previous hash. A resumed run builds it
    with `prev_hash=store.last_hash(run_id)` so the chain continues where it stopped.
    """

    def __init__(self, store: EventStore, prev_hash: str = GENESIS) -> None:
        self._store = store
        self._prev = prev_hash

    def write(self, event: Event) -> None:
        digest = chain_hash(self._prev, event)
        self._store.append(event, self._prev, digest)
        self._prev = digest


def is_pause_or_end(event: Event) -> bool:
    """True when a live stream should close after this event: the run finished, or it is now
    waiting for a person (a request was made; the stream reopens after the answer)."""
    return event.type is EventType.RUN_FINISHED or (
        event.type is EventType.APPROVAL and event.payload.get("status") == "requested"
    )

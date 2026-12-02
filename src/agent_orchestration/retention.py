"""Retention (GDPR storage limitation, ADR 0005): delete whole runs once they are old enough.

Runs are erased as a unit. Each run has its own hash chain, so deleting one leaves every other
chain intact. What counts as old is the timestamp of the run's first event (RUN_STARTED).
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from agent_orchestration.store import EventStore


def purge_older_than(
    store: EventStore, days: int, *, now: datetime | None = None, dry_run: bool = False
) -> list[UUID]:
    """Delete runs that started more than `days` days ago. Returns the run ids affected
    (with `dry_run`, the ones that would be)."""
    if days < 1:
        raise ValueError("days must be at least 1 (0 would erase every run)")
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    old = [r.run_id for r in store.runs() if r.started_at < cutoff]
    if not dry_run:
        for run_id in old:
            store.delete_run(run_id)
    return old

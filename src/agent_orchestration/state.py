"""Run state (C6): where the truth about "what has happened so far" lives."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from agent_orchestration.events import Event, EventType
from agent_orchestration.guardrails import Spend

RunStatus = Literal["new", "running", "awaiting_approval", "finished", "failed"]

# Approval statuses that close a request (APPROVAL events carry payload["status"]).
_RESOLVED = frozenset({"approved", "denied", "expired"})


@dataclass(frozen=True)
class RunState:
    """What the run knows about itself: the event log, and views derived from it.

    Only the events are stored. Everything else is a read-only property computed on demand, so
    two states are equal exactly when their logs are equal, and a view can never disagree with
    the log.
    """

    events: tuple[Event, ...]

    @classmethod
    def from_events(cls, events: Sequence[Event]) -> "RunState":
        """Rebuild the run's state from its event log (C6, option A: event sourcing).

        The events are sorted by `seq` (the recorder's order; arrival order and timestamps can
        differ), so the state is a pure function of the set of events. Nothing is cached or
        mutated: every view below is derived from `events`.

        Why event sourcing: the log is already the source of truth for money
        (`Spend.from_events`), so one truth means state can never disagree with the audit
        trail, and a run awaiting approval can resume after a restart from its events alone.
        Agents pass artifacts by value (C5), so there is no shared scratchpad that any agent
        could overwrite. Rejected: a mutable state object (it can drift from the log if one is
        updated and not the other) and a shared scratchpad (an injected worker could alter
        another's notes). The cost: rebuilding is a pass over the log, which is cheap at the
        few hundred events a run has.

        Guide: docs/concepts/c06-run-state.md
        Governance: NIST AI RMF MEASURE (traceability); ISO/IEC 42001 documented records.
        """
        return cls(events=tuple(sorted(events, key=lambda e: e.seq)))

    @property
    def spend(self) -> Spend:
        return Spend.from_events(self.events)

    @property
    def workers_run(self) -> tuple[str, ...]:
        """Workers that were handed a task, in order (one entry per HANDOFF)."""
        return tuple(
            str(e.payload["worker"])
            for e in self.events
            if e.type is EventType.HANDOFF and "worker" in e.payload
        )

    @property
    def last_verdict(self) -> dict[str, Any] | None:
        """The payload of the latest REVIEW event, or None if nothing was reviewed yet."""
        for e in reversed(self.events):
            if e.type is EventType.REVIEW:
                return dict(e.payload)
        return None

    @property
    def pending_approval_id(self) -> UUID | None:
        """The request id of the latest approval request nobody has answered, or None.

        Works over payload keys (`request_id`, `status`) of events whose type value is
        "approval", so it needs no import of approval.py.
        """
        resolved: set[str] = set()
        for e in reversed(self.events):
            if e.type.value != "approval":
                continue
            status, request_id = e.payload.get("status"), str(e.payload.get("request_id"))
            if status in _RESOLVED:
                resolved.add(request_id)
            elif status == "requested" and request_id not in resolved:
                return UUID(request_id)
        return None

    @property
    def final_report(self) -> str | None:
        """The report of the RUN_FINISHED event, or None while the run has none."""
        finished = self._finished()
        if finished is None:
            return None
        report = finished.payload.get("report")
        return report if isinstance(report, str) else None

    @property
    def status(self) -> RunStatus:
        """new, running, awaiting_approval, finished or failed (see the rules in order)."""
        if not self.events:
            return "new"
        finished = self._finished()
        if finished is not None:
            return "failed" if finished.payload.get("status") == "failed" else "finished"
        if self.pending_approval_id is not None:
            return "awaiting_approval"
        return "running"

    def _finished(self) -> Event | None:
        for e in reversed(self.events):
            if e.type is EventType.RUN_FINISHED:
                return e
        return None

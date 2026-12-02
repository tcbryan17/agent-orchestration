"""Acceptance tests for C6, RunState.from_events (option A: event sourcing).

Invariants for any design: state is a pure function of the events (rebuilding twice gives the
same answer, order of arrival is by `seq`), and an empty log is a valid, fresh run.
"""

from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from agent_orchestration.events import Event, EventType
from agent_orchestration.state import RunState

MakeEvent = Callable[..., Event]


def test_empty_log_is_a_valid_fresh_state() -> None:
    assert RunState.from_events([]) is not None


def test_rebuilding_twice_gives_the_same_state(make_event: MakeEvent) -> None:
    events = [make_event(0, type=EventType.RUN_STARTED), make_event(1, type=EventType.PLAN)]
    assert RunState.from_events(events) == RunState.from_events(events)


def test_state_does_not_depend_on_input_order(make_event: MakeEvent) -> None:
    events = [make_event(i) for i in range(3)]
    assert RunState.from_events(events) == RunState.from_events(list(reversed(events)))


def test_more_events_never_remove_information(make_event: MakeEvent) -> None:
    # Append-only: the state built from a longer log still reflects the shorter log's events.
    events = [make_event(0), make_event(1)]
    short, long = RunState.from_events(events[:1]), RunState.from_events(events)
    assert short != long


REQ = "00000000-0000-4000-8000-0000000000b1"


def approval(make_event: MakeEvent, seq: int, status: str, request_id: str = REQ) -> Event:
    kind = EventType("approval")  # added with C9; the tests below skip until it exists
    return make_event(seq, type=kind, payload={"request_id": request_id, "status": status})


needs_approval_type = pytest.mark.skipif(
    "approval" not in {t.value for t in EventType}, reason="EventType.APPROVAL not added yet"
)


def finished(make_event: MakeEvent, seq: int, **payload: Any) -> Event:
    return make_event(seq, type=EventType.RUN_FINISHED, payload=payload)


def test_status_new_running_finished_failed(make_event: MakeEvent) -> None:
    started = make_event(0, type=EventType.RUN_STARTED)
    assert RunState.from_events([]).status == "new"
    assert RunState.from_events([started]).status == "running"
    done = finished(make_event, 1, status="finished", report="R")
    assert RunState.from_events([started, done]).status == "finished"
    bad = finished(make_event, 1, status="failed", reason="guardrail")
    state = RunState.from_events([started, bad])
    assert state.status == "failed" and state.final_report is None


def test_final_report_comes_from_run_finished(make_event: MakeEvent) -> None:
    state = RunState.from_events([finished(make_event, 0, status="finished", report="R")])
    assert state.final_report == "R"


def test_workers_run_follow_handoffs_in_order(make_event: MakeEvent) -> None:
    events = [
        make_event(0, type=EventType.HANDOFF, payload={"worker": "researcher"}),
        make_event(1, type=EventType.MESSAGE),
        make_event(2, type=EventType.HANDOFF, payload={"worker": "analyst"}),
    ]
    assert RunState.from_events(events).workers_run == ("researcher", "analyst")


def test_last_verdict_is_the_latest_review(make_event: MakeEvent) -> None:
    events = [
        make_event(0, type=EventType.REVIEW, payload={"verdict": "revise"}),
        make_event(1, type=EventType.REVIEW, payload={"verdict": "approve"}),
    ]
    state = RunState.from_events(events)
    assert state.last_verdict == {"verdict": "approve"}
    assert RunState.from_events([]).last_verdict is None


def test_spend_is_derived_from_the_same_events(make_event: MakeEvent) -> None:
    events = [
        make_event(0, type=EventType.MODEL_CALL, cost_usd=Decimal("0.01")),
        make_event(1, type=EventType.REVIEW, payload={"verdict": "revise"}),
    ]
    spend = RunState.from_events(events).spend
    assert (spend.turns, spend.cost_usd, spend.revisions) == (1, Decimal("0.01"), 1)


@needs_approval_type
def test_unresolved_approval_means_awaiting_approval(make_event: MakeEvent) -> None:
    requested = approval(make_event, 1, "requested")
    state = RunState.from_events([make_event(0, type=EventType.RUN_STARTED), requested])
    assert state.status == "awaiting_approval"
    assert state.pending_approval_id == UUID(REQ)


@needs_approval_type
def test_a_resolved_approval_is_no_longer_pending(make_event: MakeEvent) -> None:
    events = [approval(make_event, 0, "requested"), approval(make_event, 1, "approved")]
    state = RunState.from_events(events)
    assert state.pending_approval_id is None and state.status == "running"


@needs_approval_type
def test_only_the_matching_request_is_resolved(make_event: MakeEvent) -> None:
    other = "00000000-0000-4000-8000-0000000000b2"
    events = [
        approval(make_event, 0, "requested"),
        approval(make_event, 1, "requested", other),
        approval(make_event, 2, "denied", other),
    ]
    assert RunState.from_events(events).pending_approval_id == UUID(REQ)

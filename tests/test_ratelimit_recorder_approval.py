"""Small units added in Phase 6: the limiter, the daily cap, Recorder.from_events and
rebuilding an approval request from a stored log."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from agent_orchestration.approval import ApprovalError, request_approval, request_from_events
from agent_orchestration.events import EventType
from agent_orchestration.ratelimit import DailySpend, SlidingWindowLimiter
from agent_orchestration.recorder import MemorySink, Recorder


def test_limiter_allows_then_refuses_then_recovers() -> None:
    now = [0.0]
    limiter = SlidingWindowLimiter(2, 60.0, clock=lambda: now[0])

    assert limiter.check("a").allowed and limiter.check("a").allowed
    refused = limiter.check("a")
    assert not refused.allowed and refused.retry_after_s == 60
    assert limiter.check("b").allowed  # another address has its own bucket
    now[0] = 61.0
    assert limiter.check("a").allowed


def test_limiter_rejects_a_zero_limit() -> None:
    with pytest.raises(ValueError):
        SlidingWindowLimiter(0, 60.0)


def test_daily_spend_reserves_settles_and_resets() -> None:
    clock = [datetime(2026, 12, 2, 23, 0, tzinfo=UTC)]
    spend = DailySpend(Decimal("1.00"), now=lambda: clock[0])

    assert spend.reserve(Decimal("0.60"))
    assert not spend.reserve(Decimal("0.60"))  # worst cases may not add up past the cap
    spend.settle(Decimal("0.60"), Decimal("0.05"))  # the run cost far less than its reserve
    assert spend.spent == Decimal("0.05")
    assert spend.reserve(Decimal("0.60"))
    assert spend.seconds_until_reset() == 3600
    clock[0] += timedelta(hours=2)  # past midnight UTC
    assert spend.spent == Decimal("0.60")  # in-flight work still counts
    assert not spend.reserve(Decimal("0.50"))
    spend.settle(Decimal("0.60"), Decimal("0.20"))
    assert spend.spent == Decimal("0.20")
    assert spend.reserve(Decimal("0.80"))


def test_from_events_seeds_memory_and_continues_seq_without_resending() -> None:
    original = Recorder()
    original.emit(agent="user", type=EventType.RUN_STARTED, text="t")
    original.emit(agent="system", type=EventType.MESSAGE, text="m")
    sink = MemorySink()

    resumed = Recorder.from_events(original.run_id, reversed(original.events), sinks=[sink])
    nxt = resumed.emit(agent="system", type=EventType.MESSAGE, text="n")

    assert nxt.seq == 2 and nxt.run_id == original.run_id
    assert [e.seq for e in resumed.events] == [0, 1, 2]
    assert [e.seq for e in sink.events] == [2]  # old events are not re-sent to sinks


def test_request_from_events_recovers_the_deliverable() -> None:
    rec = Recorder()
    call = rec.emit(
        agent="supervisor",
        type=EventType.TOOL_CALL,
        text="finish",
        payload={"tool": "finish", "input": {"report": "The report."}},
    )
    request = request_approval(
        recorder=rec, deliverable="The report.", reason="publish", parent_id=call.event_id
    )

    rebuilt = request_from_events(rec.events, request.request_id)

    assert rebuilt.deliverable == "The report."
    assert rebuilt.request_id == request.request_id
    assert rebuilt.expires_at == request.expires_at


def test_request_from_events_refuses_a_tampered_log() -> None:
    rec = Recorder()
    call = rec.emit(
        agent="supervisor",
        type=EventType.TOOL_CALL,
        text="finish",
        payload={"tool": "finish", "input": {"report": "The report."}},
    )
    request = request_approval(
        recorder=rec, deliverable="The report.", reason="publish", parent_id=call.event_id
    )
    events = rec.events
    events[0] = events[0].model_copy(
        update={"payload": {"tool": "finish", "input": {"report": "Changed."}}}
    )

    with pytest.raises(ApprovalError, match="does not match"):
        request_from_events(events, request.request_id)
    with pytest.raises(ApprovalError, match="no approval request"):
        request_from_events(rec.events, uuid4())

"""Acceptance tests for C9, approval.request_approval / resolve_approval.

Invariants: a request is recorded as an event, a
decision names a human approver, and one request cannot be resolved twice.
"""

import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from agent_orchestration.approval import (
    APPROVAL_TTL,
    ApprovalError,
    request_approval,
    resolve_approval,
)
from agent_orchestration.events import EventType
from agent_orchestration.recorder import Recorder
from agent_orchestration.state import RunState


def test_request_is_recorded_in_the_log() -> None:
    rec = Recorder()
    request = request_approval(recorder=rec, deliverable="report", reason="publish", parent_id=None)
    assert request.run_id == rec.run_id
    assert len(rec.events) >= 1


def test_decision_records_who_decided() -> None:
    rec = Recorder()
    request = request_approval(recorder=rec, deliverable="r", reason="publish", parent_id=None)
    before = len(rec.events)
    decision = resolve_approval(
        recorder=rec, request=request, approver="owner", approved=True, note="ok"
    )
    assert decision.approver == "owner" and decision.approved
    assert len(rec.events) > before


def test_a_request_cannot_be_resolved_twice() -> None:
    rec = Recorder()
    request = request_approval(recorder=rec, deliverable="r", reason="publish", parent_id=None)
    resolve_approval(recorder=rec, request=request, approver="owner", approved=True, note="")
    with pytest.raises(ApprovalError):
        resolve_approval(recorder=rec, request=request, approver="owner", approved=False, note="")


def test_request_event_binds_the_deliverable_hash_and_an_expiry() -> None:
    rec = Recorder()
    request = request_approval(
        recorder=rec, deliverable="the report", reason="publish", parent_id=None
    )
    (event,) = rec.events
    assert event.type is EventType.APPROVAL and event.agent == "system"
    assert event.payload["status"] == "requested" and event.payload["reason"] == "publish"
    assert event.payload["deliverable_sha256"] == hashlib.sha256(b"the report").hexdigest()
    assert event.payload["request_id"] == str(request.request_id)
    assert request.expires_at - datetime.now(UTC) <= APPROVAL_TTL
    assert request.expires_at > datetime.now(UTC) + APPROVAL_TTL - timedelta(minutes=1)


def test_the_log_alone_says_the_run_is_waiting_then_not() -> None:
    rec = Recorder()
    request = request_approval(recorder=rec, deliverable="r", reason="publish", parent_id=None)
    assert RunState.from_events(rec.events).status == "awaiting_approval"
    resolve_approval(recorder=rec, request=request, approver="owner", approved=True, note="")
    state = RunState.from_events(rec.events)
    assert state.pending_approval_id is None


@pytest.mark.parametrize("approver", ["", "   ", "claude", "Claude-opus", "CLAUDE"])
def test_models_and_blank_names_cannot_approve(approver: str) -> None:
    rec = Recorder()
    request = request_approval(recorder=rec, deliverable="r", reason="publish", parent_id=None)
    with pytest.raises(ApprovalError):
        resolve_approval(recorder=rec, request=request, approver=approver, approved=True, note="")
    assert len(rec.events) == 1  # nothing was recorded


def test_a_request_from_another_run_cannot_be_resolved_here() -> None:
    request = request_approval(
        recorder=Recorder(), deliverable="r", reason="publish", parent_id=None
    )
    with pytest.raises(ApprovalError, match="no approval request"):
        resolve_approval(
            recorder=Recorder(), request=request, approver="owner", approved=True, note=""
        )


def test_an_expired_request_is_recorded_as_expired_and_refused() -> None:
    rec = Recorder()
    request = request_approval(recorder=rec, deliverable="r", reason="publish", parent_id=None)
    late = request.expires_at + timedelta(seconds=1)
    with pytest.raises(ApprovalError, match="expired"):
        resolve_approval(
            recorder=rec, request=request, approver="owner", approved=True, note="", now=late
        )
    assert rec.events[-1].payload["status"] == "expired"
    with pytest.raises(ApprovalError, match="already resolved"):
        resolve_approval(recorder=rec, request=request, approver="owner", approved=True, note="")


def test_a_denial_is_recorded_with_the_approver_and_note() -> None:
    rec = Recorder()
    request = request_approval(recorder=rec, deliverable="r", reason="publish", parent_id=None)
    decision = resolve_approval(
        recorder=rec, request=request, approver="owner", approved=False, note="figures look off"
    )
    assert not decision.approved
    last = rec.events[-1]
    assert last.payload == {
        "request_id": str(request.request_id),
        "status": "denied",
        "approver": "owner",
        "note": "figures look off",
    }
    assert last.parent_id == rec.events[0].event_id

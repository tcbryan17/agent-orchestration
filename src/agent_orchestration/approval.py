"""Human approval (C9): a person signs off before a deliverable counts as published.

Two functions: the request (the run pauses) and the resolution (a person answers, and the run
resumes, later via the API in Phase 6). Implemented by Claude at the owner's request
(2026-12-02). Both are recorded as APPROVAL events, not GUARDRAIL: a person's decision is not
a limit firing.
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from agent_orchestration.events import Event, EventType
from agent_orchestration.recorder import Recorder

ApprovalStatus = Literal["requested", "approved", "denied", "expired"]

# TODO(human) APPROVAL_TTL: how long a request waits for a person. Options: 1 day (stale
# drafts disappear) / 7 days / no expiry (a forgotten request waits forever). Default: 7 days,
# because the owner reviews on weekends and an expired request only costs a new run.
APPROVAL_TTL = timedelta(days=7)

_CLOSED = frozenset({"approved", "denied", "expired"})


class ApprovalError(ValueError):
    """A request cannot be resolved: unknown, already resolved, expired or a bad approver."""


@dataclass(frozen=True)
class ApprovalRequest:
    """A deliverable waiting for a person. Minimal; change this if your design needs it."""

    request_id: UUID
    run_id: UUID
    deliverable: str
    reason: str  # why a person is needed: "publish", "guardrail tripped", ...
    expires_at: datetime  # after this the request can only be recorded as expired


@dataclass(frozen=True)
class ApprovalDecision:
    """A person's answer. Minimal; change this if your design needs it."""

    request_id: UUID
    approved: bool
    approver: str  # who decided; never a model
    note: str = ""


def _approval_events(recorder: Recorder, request_id: UUID) -> list[Event]:
    return [
        e
        for e in recorder.events
        if e.type is EventType.APPROVAL and e.payload.get("request_id") == str(request_id)
    ]


def request_approval(
    *, recorder: Recorder, deliverable: str, reason: str, parent_id: UUID | None
) -> ApprovalRequest:
    """Pause the run and ask a person to approve `deliverable` (C9).

    Where a person signs off (option B): before publishing, and on escalation (max revisions
    reached, a policy flag, a guardrail stop with a draft). Not before every handoff: that
    makes a person the bottleneck, which defeats the point of agents. The orchestrator decides
    when to call this; TODO(human) APPROVAL_POINTS: where approval is required. Options: A only
    before publishing / B publishing plus exceptions (default: one gate, and a person handles
    the cases the machine could not settle) / C before every handoff.

    Mechanism: an APPROVAL event with status "requested" is appended to the log, and the run
    stops with status `awaiting_approval`. Nothing else is stored: `RunState` (C6) rebuilds
    "waiting" from the log, so the run can resume after a restart. The event carries the
    SHA-256 of the deliverable, binding the later decision to the exact text approved, and an
    expiry (`APPROVAL_TTL`): a request nobody answers cannot be approved later by accident.

    Guide: docs/concepts/c09-human-approval.md
    Governance: EU AI Act Art. 14-style human oversight; NIST AI RMF MANAGE; ISO/IEC 42001
    human oversight.
    """
    request = ApprovalRequest(
        request_id=uuid4(),
        run_id=recorder.run_id,
        deliverable=deliverable,
        reason=reason,
        expires_at=datetime.now(UTC) + APPROVAL_TTL,
    )
    recorder.emit(
        agent="system",
        type=EventType.APPROVAL,
        text=f"approval requested: {reason}",
        parent_id=parent_id,
        payload={
            "request_id": str(request.request_id),
            "status": "requested",
            "reason": reason,
            "deliverable_sha256": hashlib.sha256(deliverable.encode("utf-8")).hexdigest(),
            "expires_at": request.expires_at.isoformat(),
        },
    )
    return request


def resolve_approval(
    *,
    recorder: Recorder,
    request: ApprovalRequest,
    approver: str,
    approved: bool,
    note: str,
    now: datetime | None = None,
) -> ApprovalDecision:
    """Record a person's decision so the run can resume or stop (C9).

    Checks, in order, each raising `ApprovalError`: the approver is a non-empty name that is
    not a model (anything starting with "claude" is refused, since a model approving its own
    team's work is not oversight); the request was really made in this run's log; it has not
    been resolved already (one request, one decision); it has not expired (an expiry is
    recorded as status "expired", then raised).

    The approver is RECORDED here, not verified. Verifying identity is the API's job (Phase 6:
    an admin token). A denial ends the run as failed, with no automatic revise: a person said
    no, and they can start a new run. `now` is injectable for tests.

    Guide: docs/concepts/c09-human-approval.md
    Governance: EU AI Act Art. 14-style human oversight; NIST AI RMF MANAGE; ISO/IEC 42001
    human oversight.
    """
    name = approver.strip()
    if not name or name.lower().startswith("claude"):
        raise ApprovalError("approver must be a named person, not empty and not a model")
    events = _approval_events(recorder, request.request_id)
    asked = next((e for e in events if e.payload.get("status") == "requested"), None)
    if asked is None:
        raise ApprovalError(f"no approval request {request.request_id} in this run")
    if any(e.payload.get("status") in _CLOSED for e in events):
        raise ApprovalError(f"approval request {request.request_id} is already resolved")

    def close(status: ApprovalStatus, text: str) -> None:
        recorder.emit(
            agent="human",
            type=EventType.APPROVAL,
            text=text,
            parent_id=asked.event_id,
            payload={
                "request_id": str(request.request_id),
                "status": status,
                "approver": name,
                "note": note,
            },
        )

    if (now or datetime.now(UTC)) > request.expires_at:
        close("expired", f"approval request expired before {name} answered")
        raise ApprovalError(f"approval request {request.request_id} has expired")
    status: ApprovalStatus = "approved" if approved else "denied"
    close(status, f"{status} by {name}" + (f": {note}" if note else ""))
    return ApprovalDecision(
        request_id=request.request_id, approved=approved, approver=name, note=note
    )


def request_from_events(events: list[Event], request_id: UUID) -> ApprovalRequest:
    """Rebuild an `ApprovalRequest` from a stored log (resume after a restart, Phase 6).

    The request event stores only the SHA-256 of the deliverable, not the text. The text is the
    `report` input of the `finish` call that the request event hangs off, so it is found there
    and re-hashed: if the two disagree the log was altered, and we refuse rather than approve
    unknown text. Raises `ApprovalError` when the request, the call or the match is missing.
    """
    asked = next(
        (
            e
            for e in events
            if e.type is EventType.APPROVAL
            and e.payload.get("request_id") == str(request_id)
            and e.payload.get("status") == "requested"
        ),
        None,
    )
    if asked is None:
        raise ApprovalError(f"no approval request {request_id} in this run")
    call = next((e for e in events if e.event_id == asked.parent_id), None)
    report = call.payload.get("input", {}).get("report") if call else None
    if not isinstance(report, str):
        raise ApprovalError(f"approval request {request_id} has no deliverable in the log")
    if hashlib.sha256(report.encode("utf-8")).hexdigest() != asked.payload.get(
        "deliverable_sha256"
    ):
        raise ApprovalError(f"approval request {request_id}: deliverable does not match its hash")
    return ApprovalRequest(
        request_id=request_id,
        run_id=asked.run_id,
        deliverable=report,
        reason=str(asked.payload.get("reason", "")),
        expires_at=datetime.fromisoformat(str(asked.payload["expires_at"])),
    )

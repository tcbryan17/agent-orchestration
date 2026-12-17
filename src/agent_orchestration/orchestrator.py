"""The orchestrator: ties the supervisor, workers, release gate and approval into one run.

This is plumbing around the concepts (C1 loop, C5 handoff, C8 reviewer, C9 approval, C10
policy, C11 provenance); the concept code lives in its own modules. What this module owns is
the ORDER of things:

    RUN_STARTED -> supervisor loop (delegate_* tools run workers; `finish` runs the release
    gate) -> either awaiting approval, or failed. A person's answer then resumes the run.

The release gate (`finish`) is where no unreviewed output can slip through: policy, then
provenance, then (only if those pass) the reviewer model, then a decision (`next_step`).
Nothing is ever marked finished without a person's approval.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from agent_orchestration.agents.specs import SPECS, AgentSpec
from agent_orchestration.approval import (
    ApprovalError,
    ApprovalRequest,
    request_approval,
    resolve_approval,
)
from agent_orchestration.events import Event, EventType
from agent_orchestration.guardrails import Limits, Spend
from agent_orchestration.llm import MessagesClient
from agent_orchestration.loop import run_agent
from agent_orchestration.manifest import build_manifest
from agent_orchestration.policy import check_policy
from agent_orchestration.prompts import load_prompt
from agent_orchestration.provenance import check_claims, filing_evidence
from agent_orchestration.recorder import Recorder
from agent_orchestration.reviewer import Verdict, next_step, record_verdict, review
from agent_orchestration.supervisor import Artifact, WorkerResult, delegate, supervisor_tools
from agent_orchestration.tools.base import ToolOutcome
from agent_orchestration.tools.dispatch import ToolFn, bind

RunStatus = Literal["awaiting_approval", "failed", "finished"]

DEFAULT_LIMITS = Limits()  # frozen, so one shared default is safe

# The order work flows in. A worker is given the latest result of each worker BEFORE it.
WORKER_ORDER = ("researcher", "analyst", "writer")


@dataclass(frozen=True)
class RunOutcome:
    """How a run ended (or where it is waiting)."""

    run_id: UUID
    status: RunStatus
    report: str | None
    approval: ApprovalRequest | None
    stop_reason: str
    turns: int
    cost_usd: Decimal


def _outcome(
    recorder: Recorder,
    status: RunStatus,
    stop_reason: str,
    report: str | None = None,
    approval: ApprovalRequest | None = None,
) -> RunOutcome:
    spent = Spend.from_events(recorder.events)
    return RunOutcome(
        run_id=recorder.run_id,
        status=status,
        report=report,
        approval=approval,
        stop_reason=stop_reason,
        turns=spent.turns,
        cost_usd=spent.cost_usd,
    )


def _latest(recorder: Recorder, type: EventType) -> Event:
    """The newest event of a type. Tools run one at a time, so the latest TOOL_CALL is the
    one being executed right now."""
    return next(e for e in reversed(recorder.events) if e.type is type)


def run_task(
    *,
    task: str,
    client: MessagesClient,
    recorder: Recorder,
    registry: Mapping[str, ToolFn],
    specs: Mapping[str, AgentSpec] = SPECS,
    limits: Limits = DEFAULT_LIMITS,
    public: bool = False,
) -> RunOutcome:
    """Run one task end to end. Returns awaiting_approval or failed, never "finished":
    only a person's answer (`resume_after_approval`) finishes a run."""
    started = recorder.emit(
        agent="user",
        type=EventType.RUN_STARTED,
        text=task,
        payload={
            "public": public,
            "manifest": build_manifest(
                run_id=recorder.run_id, specs=specs, limits=limits
            ).model_dump(mode="json"),
        },
    )
    latest: dict[str, WorkerResult] = {}  # worker name -> its most recent result
    waiting: list[ApprovalRequest] = []  # set when finish hands the report to a person
    ended: list[Event] = []  # set when finish fails the run

    def delegate_to(worker: str) -> ToolFn:
        def run(tool_input: dict[str, Any]) -> ToolOutcome:
            brief = tool_input.get("brief")
            if not isinstance(brief, str) or not brief.strip():
                return ToolOutcome("delegate needs a non-empty brief", is_error=True)
            # Attach, by value, the latest result of every earlier worker. A worker that is
            # being re-run also gets its own previous output, so a revision can edit a draft.
            earlier = WORKER_ORDER[: WORKER_ORDER.index(worker)]
            artifacts = [
                Artifact(
                    name=n, content=latest[n].text, source_event_ids=latest[n].source_event_ids
                )
                for n in earlier
                if n in latest
            ]
            if worker in latest:
                previous = latest[worker]
                artifacts.append(
                    Artifact(f"{worker}_previous", previous.text, previous.source_event_ids)
                )
            result = delegate(
                client=client,
                recorder=recorder,
                worker=specs[worker],
                brief=brief,
                artifacts=artifacts,
                limits=limits,
                parent_id=_latest(recorder, EventType.TOOL_CALL).event_id,
                registry=registry,
            )
            latest[worker] = result
            text = result.text
            if result.stop_reason != "end_turn":
                text = f"[{worker} stopped early: {result.stop_reason}]\n{text}"
            return ToolOutcome(
                content=text,
                source={
                    "worker": worker,
                    "source_event_ids": [str(i) for i in result.source_event_ids],
                },
            )

        return run

    def finish(tool_input: dict[str, Any]) -> ToolOutcome:
        """The release gate. A deterministic failure never reaches the reviewer model."""
        report = tool_input.get("report")
        if not isinstance(report, str) or not report.strip():
            return ToolOutcome("finish needs a non-empty report", is_error=True)
        call = _latest(recorder, EventType.TOOL_CALL)

        # (a) content policy
        policy = check_policy(report)
        if policy.action != "allow":
            recorder.emit(
                agent="system",
                type=EventType.GUARDRAIL,
                text=f"content policy {policy.action}: {'; '.join(policy.findings)}",
                parent_id=call.event_id,
                payload={
                    "limit": "content_policy",
                    "action": policy.action,
                    "findings": list(policy.findings),
                },
            )
        # (b) provenance
        unsupported = check_claims(report, recorder.events)
        blocked = policy.action == "block" or bool(unsupported)

        # (c) a deterministic failure needs no model's opinion (and saves a call)
        if blocked:
            notes = "; ".join(
                [*(f"content policy: {f}" for f in policy.findings if policy.action == "block")]
                + [f"{u.reason} (in: {u.claim})" for u in unsupported]
            )
            verdict = Verdict(approved=False, notes=notes)
            review_event = record_verdict(
                recorder=recorder,
                verdict=verdict,
                parent_id=call.event_id,
                agent="system",
                source="automated",
            )
        else:
            flags = [f"content policy flag: {f}" for f in policy.findings]
            verdict = review(
                client=client,
                recorder=recorder,
                reviewer=specs["reviewer"],
                deliverable=report,
                parent_id=call.event_id,
                findings=flags,
                evidence=filing_evidence(recorder.events),
                limits=limits,
            )
            review_event = _latest(recorder, EventType.REVIEW)

        # (d) decide, with the spend as it was BEFORE this verdict counted as a revision
        spent = Spend.from_events([e for e in recorder.events if e is not review_event])
        step = next_step(verdict, spent, limits)

        # (e) act on it
        if step == "ship":
            reason = "publish"
            if policy.findings:
                reason += f" (policy flags: {'; '.join(policy.findings)})"
            request = request_approval(
                recorder=recorder, deliverable=report, reason=reason, parent_id=call.event_id
            )
            waiting.append(request)
            return ToolOutcome("submitted for approval", stop=True)
        if step == "revise":
            return ToolOutcome(
                f"The release check asked for a revision: {verdict.notes}. Fix it (delegate "
                "again if needed), then call finish again."
            )
        if step == "escalate" and not blocked:
            request = request_approval(
                recorder=recorder,
                deliverable=report,
                reason=f"escalated: {verdict.notes}",
                parent_id=call.event_id,
            )
            waiting.append(request)
            return ToolOutcome("escalated to a person for a decision", stop=True)
        failure = "release_checks_failed" if step == "escalate" else step
        ended.append(
            recorder.emit(
                agent="system",
                type=EventType.RUN_FINISHED,
                text=f"run failed: {failure}",
                parent_id=call.event_id,
                payload={"status": "failed", "reason": failure},
            )
        )
        return ToolOutcome(f"run failed: {failure}", is_error=True, stop=True)

    tools: dict[str, ToolFn] = {f"delegate_{w}": delegate_to(w) for w in WORKER_ORDER}
    tools["finish"] = finish
    supervisor = specs["supervisor"]
    result = run_agent(
        client=client,
        recorder=recorder,
        agent="supervisor",
        model=supervisor.model,
        system=load_prompt(supervisor.prompt_file).text,
        task=task,
        tools=supervisor_tools(specs),
        dispatch=bind(tools, supervisor.tools),
        limits=limits,
        parent_id=started.event_id,
        max_tokens=supervisor.max_tokens,
    )

    if waiting:
        request = waiting[-1]
        return _outcome(
            recorder, "awaiting_approval", result.stop_reason, request.deliverable, request
        )
    if ended:
        return _outcome(recorder, "failed", result.stop_reason)
    # The supervisor stopped without a terminal finish (a guardrail, a refusal, max_tokens, or
    # it simply answered in text). No unreviewed output is ever presented as finished.
    recorder.emit(
        agent="system",
        type=EventType.RUN_FINISHED,
        text=f"run failed: supervisor stopped with {result.stop_reason} before finish",
        parent_id=started.event_id,
        payload={"status": "failed", "reason": result.stop_reason},
    )
    return _outcome(recorder, "failed", result.stop_reason)


def resume_after_approval(
    *,
    recorder: Recorder,
    request: ApprovalRequest,
    approver: str,
    approved: bool,
    note: str = "",
) -> RunOutcome:
    """A person answered: record it, then end the run (finished if approved, else failed).

    A denial is final (no automatic revise). An expired request fails the run and the
    `ApprovalError` is re-raised so the caller can tell the person.
    """
    if approved and (
        check_policy(request.deliverable).action == "block"
        or check_claims(request.deliverable, recorder.events)
    ):
        raise ApprovalError("report does not pass the current release checks")
    try:
        resolve_approval(
            recorder=recorder, request=request, approver=approver, approved=approved, note=note
        )
    except ApprovalError:
        last = recorder.events[-1]
        if last.type is EventType.APPROVAL and last.payload.get("status") == "expired":
            recorder.emit(
                agent="system",
                type=EventType.RUN_FINISHED,
                text="run failed: approval expired",
                parent_id=last.event_id,
                payload={"status": "failed", "reason": "approval_expired"},
            )
        raise
    answer = _latest(recorder, EventType.APPROVAL)
    if approved:
        recorder.emit(
            agent="system",
            type=EventType.RUN_FINISHED,
            text=f"run finished: approved by {approver}",
            parent_id=answer.event_id,
            payload={"status": "finished", "report": request.deliverable},
        )
        return _outcome(recorder, "finished", "approved", request.deliverable)
    recorder.emit(
        agent="system",
        type=EventType.RUN_FINISHED,
        text=f"run failed: denied by {approver}",
        parent_id=answer.event_id,
        payload={"status": "failed", "reason": "denied"},
    )
    return _outcome(recorder, "failed", "denied")

"""Full scripted runs of the orchestrator: supervisor, workers, release gate and approval.

No network and no key: one `ScriptedClient` plays every agent in call order, so each script
below is the exact sequence of model calls a run makes.
"""

from decimal import Decimal
from typing import Any

import pytest

from agent_orchestration.approval import ApprovalError, request_approval
from agent_orchestration.audit import AuditChainSink, verify_chain
from agent_orchestration.events import Event, EventType
from agent_orchestration.fakes import ScriptedClient, make_message, text_reply, tool_call
from agent_orchestration.guardrails import Limits, Spend
from agent_orchestration.llm import Message, TextBlock, ToolUseBlock
from agent_orchestration.orchestrator import RunOutcome, resume_after_approval, run_task
from agent_orchestration.recorder import Recorder
from agent_orchestration.state import RunState
from agent_orchestration.tools.base import ToolOutcome
from agent_orchestration.tools.dispatch import ToolFn
from agent_orchestration.tools.registry import calculator_tool

FACTS = (
    "DraftKings revenue (us-gaap:Revenues, USD), annual, from SEC XBRL:\n"
    "FY2024 (period end 2024-12-31): 4767698000 USD [10-K, accn 0001883685-25-000005, "
    "filed 2025-02-14]"
)
GOOD = (
    "DraftKings reported revenue of $4.8bn in FY2024 (10-K).\n"
    "Limits of this data: one filing, no forecasts."
)
BAD = "DraftKings reported revenue of $9.9bn in FY2024 (10-K).\nLimits of this data: none."
OK_CHECKS = {"sourced": True, "arithmetic": True, "in_scope": True, "no_betting_advice": True}

REGISTRY: dict[str, ToolFn] = {
    "edgar_company_facts": lambda _i: ToolOutcome(FACTS),
    "calculator": calculator_tool,
}


def delegate_call(worker: str, brief: str, *, plan: str = "") -> Message:
    blocks: list[TextBlock | ToolUseBlock] = []
    if plan:
        blocks.append(TextBlock(type="text", text=plan))
    blocks.append(
        ToolUseBlock(
            type="tool_use", id="toolu_d", name=f"delegate_{worker}", input={"brief": brief}
        )
    )
    return make_message(blocks, stop_reason="tool_use")


def finish_call(report: str) -> Message:
    return tool_call("finish", {"report": report}, tool_id="toolu_f")


def verdict_call(approved: bool = True, notes: str = "checked", **checks: bool) -> Message:
    return tool_call(
        "submit_verdict",
        {"approved": approved, "notes": notes, "checks": {**OK_CHECKS, **checks}},
        tool_id="toolu_v",
    )


def pipeline(writer_text: str = GOOD) -> list[Message]:
    """Supervisor plans and delegates researcher -> analyst -> writer (8 model calls)."""
    return [
        delegate_call(
            "researcher", "DraftKings FY2024 revenue.", plan="Plan: research, then write."
        ),
        tool_call("edgar_company_facts", {"company": "DraftKings", "metric": "revenue"}),
        text_reply("DraftKings FY2024 revenue: 4767698000 USD."),
        delegate_call("analyst", "Convert revenue to billions."),
        tool_call("calculator", {"expression": "4767698000 / 1000000000"}),
        text_reply("Revenue is 4.767698 billion USD."),
        delegate_call("writer", "Write the briefing."),
        text_reply(writer_text),
    ]


def run(
    script: list[Message], *, limits: Limits | None = None
) -> tuple[RunOutcome, Recorder, ScriptedClient, AuditChainSink]:
    client = ScriptedClient(script)
    chain = AuditChainSink()
    rec = Recorder(sinks=[chain])
    outcome = run_task(
        task="Summarise DraftKings revenue.",
        client=client,
        recorder=rec,
        registry=REGISTRY,
        limits=limits or Limits(),
    )
    return outcome, rec, client, chain


def of_type(rec: Recorder, kind: EventType) -> list[Event]:
    return [e for e in rec.events if e.type is kind]


def assert_tree(rec: Recorder) -> None:
    events = rec.events
    ids = {e.event_id for e in events}
    for e in events:
        if e.type is EventType.RUN_STARTED:
            assert e.parent_id is None
        else:
            assert e.parent_id in ids, f"{e.type} seq {e.seq} has no valid parent"
    assert events[0].type is EventType.RUN_STARTED


def test_full_run_ends_awaiting_approval_with_a_complete_tree() -> None:
    outcome, rec, _, chain = run([*pipeline(), finish_call(GOOD), verdict_call()])

    assert outcome.status == "awaiting_approval" and outcome.report == GOOD
    assert outcome.approval is not None and outcome.approval.reason == "publish"
    assert outcome.stop_reason == "tool_stop" and outcome.turns == 10
    assert_tree(rec)
    assert verify_chain(chain.entries)

    state = RunState.from_events(rec.events)
    assert state.status == "awaiting_approval"
    assert state.pending_approval_id == outcome.approval.request_id
    assert state.workers_run == ("researcher", "analyst", "writer")
    assert state.last_verdict is not None and state.last_verdict["verdict"] == "approve"
    assert state.final_report is None  # nothing is finished until a person approves


def test_events_hang_off_the_right_parents() -> None:
    _, rec, _, _ = run([*pipeline(), finish_call(GOOD), verdict_call()])
    by_id = {e.event_id: e for e in rec.events}

    for handoff in of_type(rec, EventType.HANDOFF):
        assert by_id[handoff.parent_id].type is EventType.TOOL_CALL  # type: ignore[index]
        assert by_id[handoff.parent_id].agent == "supervisor"  # type: ignore[index]
    for call in of_type(rec, EventType.TOOL_CALL):
        assert by_id[call.parent_id].type is EventType.MODEL_CALL  # type: ignore[index]
    for result in of_type(rec, EventType.TOOL_RESULT):
        assert by_id[result.parent_id].type is EventType.TOOL_CALL  # type: ignore[index]
    worker_calls = [e for e in of_type(rec, EventType.MODEL_CALL) if e.agent == "researcher"]
    assert by_id[worker_calls[0].parent_id].type is EventType.HANDOFF  # type: ignore[index]
    (review,) = of_type(rec, EventType.REVIEW)
    assert by_id[review.parent_id].payload["tool"] == "finish"  # type: ignore[index]
    # The supervisor's plan text is recorded as a MESSAGE under its model call.
    plan = next(e for e in of_type(rec, EventType.MESSAGE) if e.text.startswith("Plan:"))
    assert by_id[plan.parent_id].type is EventType.MODEL_CALL  # type: ignore[index]


def test_run_started_records_the_manifest_and_the_task() -> None:
    _, rec, _, _ = run([*pipeline(), finish_call(GOOD), verdict_call()])
    started = rec.events[0]
    assert started.text == "Summarise DraftKings revenue."
    assert started.payload["manifest"]["max_turns"] == 30


def test_later_workers_get_earlier_results_by_value() -> None:
    _, _, client, _ = run([*pipeline(), finish_call(GOOD), verdict_call()])
    analyst_task = str(client.requests[4].messages[0]["content"])
    writer_task = str(client.requests[7].messages[0]["content"])
    assert "Convert revenue to billions." in analyst_task
    assert "DraftKings FY2024 revenue: 4767698000 USD." in analyst_task
    assert '<artifact name="researcher">' in analyst_task
    assert (
        '<artifact name="researcher">' in writer_task and '<artifact name="analyst">' in writer_task
    )
    # A worker never sees the supervisor's conversation.
    assert "Plan: research" not in str(client.requests[4])


def test_an_unsourced_figure_is_sent_back_for_revision_without_the_reviewer() -> None:
    # The writer's own prose contains $9.9bn too: worker text must not count as evidence.
    script = [*pipeline(BAD), finish_call(BAD), finish_call(GOOD), verdict_call()]
    outcome, rec, client, _ = run(script)

    assert outcome.status == "awaiting_approval" and outcome.report == GOOD
    reviews = of_type(rec, EventType.REVIEW)
    assert [r.payload["verdict"] for r in reviews] == ["revise", "approve"]
    assert reviews[0].payload["source"] == "automated" and "$9.9bn" in reviews[0].payload["notes"]
    first_finish = of_type(rec, EventType.TOOL_RESULT)[-3]
    assert "asked for a revision" in first_finish.text and not first_finish.payload["is_error"]
    reviewer_calls = [e for e in of_type(rec, EventType.MODEL_CALL) if e.agent == "reviewer"]
    assert len(reviewer_calls) == 1  # the deterministic failure never reached the model
    assert len(client.requests) == len(script)  # the reviewer ran once, not twice
    assert_tree(rec)


def test_max_revisions_for_unsourced_claims_fails_closed() -> None:
    script = [*pipeline(BAD), finish_call(BAD), finish_call(BAD), finish_call(BAD)]
    outcome, rec, _, _ = run(script)

    assert outcome.status == "failed"
    assert outcome.approval is None and outcome.report is None
    assert Spend.from_events(rec.events).revisions == 3
    assert_tree(rec)


def test_a_betting_tip_is_blocked_and_recorded() -> None:
    tip = "Revenue was $4.8bn, so bet on DraftKings stock. Limits of this data: none."
    script = [*pipeline(tip), finish_call(tip), text_reply("I give up.")]
    outcome, rec, _, _ = run(script)

    (guardrail,) = [e for e in of_type(rec, EventType.GUARDRAIL)]
    assert guardrail.payload["action"] == "block" and guardrail.payload["limit"] == "content_policy"
    (review,) = of_type(rec, EventType.REVIEW)
    assert review.payload["verdict"] == "revise" and review.agent == "system"
    assert outcome.status == "failed"  # the supervisor never produced a clean report


def test_a_policy_flag_goes_to_the_reviewer_and_to_the_person() -> None:
    flagged = GOOD + "\nPromotional costs include free bets for new customers."
    outcome, rec, client, _ = run([*pipeline(flagged), finish_call(flagged), verdict_call()])

    assert outcome.status == "awaiting_approval"
    assert outcome.approval is not None and "policy flags" in outcome.approval.reason
    assert [g.payload["action"] for g in of_type(rec, EventType.GUARDRAIL)] == ["flag"]
    assert "content policy flag: free-bet" in str(client.requests[-1].messages[0]["content"])


def test_a_reviewer_revise_verdict_sends_the_work_back_once() -> None:
    script = [
        *pipeline(),
        finish_call(GOOD),
        verdict_call(False, "paragraph 1: add the filing type", in_scope=False),
        finish_call(GOOD),
        verdict_call(),
    ]
    outcome, rec, _, _ = run(script)
    assert outcome.status == "awaiting_approval"
    assert [r.payload["verdict"] for r in of_type(rec, EventType.REVIEW)] == ["revise", "approve"]
    revised = of_type(rec, EventType.TOOL_RESULT)[-3]
    assert "paragraph 1: add the filing type" in revised.text


def test_the_turn_cap_ends_the_run_as_failed() -> None:
    script = [delegate_call("researcher", "DraftKings revenue."), text_reply("done")]
    outcome, rec, _, _ = run(script, limits=Limits(max_turns=2))

    assert outcome.status == "failed" and outcome.stop_reason == "guardrail"
    assert [g.payload["limit"] for g in of_type(rec, EventType.GUARDRAIL)] == ["budget"]
    finished = of_type(rec, EventType.RUN_FINISHED)
    assert len(finished) == 1 and finished[0].payload["status"] == "failed"
    assert RunState.from_events(rec.events).status == "failed"
    assert outcome.turns == 2
    assert_tree(rec)


def test_a_supervisor_that_never_calls_finish_fails_the_run() -> None:
    outcome, rec, _, _ = run([text_reply("Here is my answer: revenue was $4.8bn.")])
    assert outcome.status == "failed" and outcome.report is None
    assert of_type(rec, EventType.RUN_FINISHED)[0].payload["reason"] == "end_turn"


def test_a_refusal_fails_the_run() -> None:
    outcome, _, _, _ = run([text_reply("I cannot help.", stop_reason="refusal")])
    assert outcome.status == "failed" and outcome.stop_reason == "refusal"


def test_empty_brief_and_empty_report_are_error_results() -> None:
    script = [
        tool_call("delegate_researcher", {"brief": "  "}, tool_id="a"),
        tool_call("finish", {"report": ""}, tool_id="b"),
        text_reply("ok"),
    ]
    _, rec, _, _ = run(script)
    results = of_type(rec, EventType.TOOL_RESULT)
    assert all(r.payload["is_error"] for r in results) and len(results) == 2


def approved_run() -> tuple[RunOutcome, Recorder, AuditChainSink]:
    outcome, rec, _, chain = run([*pipeline(), finish_call(GOOD), verdict_call()])
    return outcome, rec, chain


def test_approval_resumes_and_finishes_the_run() -> None:
    outcome, rec, chain = approved_run()
    assert outcome.approval is not None
    done = resume_after_approval(
        recorder=rec, request=outcome.approval, approver="owner", approved=True, note="ok"
    )
    assert done.status == "finished" and done.report == GOOD
    state = RunState.from_events(rec.events)
    assert state.status == "finished" and state.final_report == GOOD
    assert state.pending_approval_id is None
    assert_tree(rec)
    assert verify_chain(chain.entries)


def test_a_request_cannot_be_resolved_twice_through_the_orchestrator() -> None:
    outcome, rec, _ = approved_run()
    assert outcome.approval is not None
    resume_after_approval(recorder=rec, request=outcome.approval, approver="owner", approved=True)
    with pytest.raises(ApprovalError):
        resume_after_approval(
            recorder=rec, request=outcome.approval, approver="owner", approved=False
        )


def test_legacy_request_cannot_approve_a_blocked_report() -> None:
    rec = Recorder()
    parent = rec.emit(agent="system", type=EventType.RUN_STARTED, text="task")
    request = request_approval(
        recorder=rec,
        deliverable="Bet on DraftKings.",
        reason="escalated",
        parent_id=parent.event_id,
    )

    with pytest.raises(ApprovalError, match="release checks"):
        resume_after_approval(recorder=rec, request=request, approver="owner", approved=True)
    assert RunState.from_events(rec.events).status == "awaiting_approval"


def test_a_denial_fails_the_run_with_no_automatic_revision() -> None:
    outcome, rec, _ = approved_run()
    assert outcome.approval is not None
    done = resume_after_approval(
        recorder=rec, request=outcome.approval, approver="owner", approved=False, note="no"
    )
    assert done.status == "failed" and done.report is None and done.stop_reason == "denied"
    assert RunState.from_events(rec.events).status == "failed"


def test_a_model_cannot_approve_its_own_run() -> None:
    outcome, rec, _ = approved_run()
    assert outcome.approval is not None
    with pytest.raises(ApprovalError):
        resume_after_approval(
            recorder=rec, request=outcome.approval, approver="claude", approved=True
        )
    assert RunState.from_events(rec.events).status == "awaiting_approval"


def test_an_expired_request_fails_the_run() -> None:
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    outcome, rec, _ = approved_run()
    assert outcome.approval is not None
    stale = replace(outcome.approval, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(ApprovalError, match="expired"):
        resume_after_approval(recorder=rec, request=stale, approver="owner", approved=True)
    state = RunState.from_events(rec.events)
    assert state.status == "failed"


def test_cost_is_summed_from_the_events() -> None:
    outcome, rec, _, _ = run([*pipeline(), finish_call(GOOD), verdict_call()])
    total: Decimal = sum((e.cost_usd or Decimal(0) for e in rec.events), Decimal(0))
    assert outcome.cost_usd == total > 0


def test_an_agent_text_reply_after_a_tool_error_does_not_end_the_run_early() -> None:
    # Sanity check on the scripts above: a worker's tool error is data, not a crash.
    bad_tool: Any = tool_call("edgar_company_facts", {"company": "Nobody", "metric": "revenue"})
    script = [
        delegate_call("researcher", "x"),
        bad_tool,
        text_reply("not found"),
        text_reply("giving up"),
    ]
    registry_error: dict[str, ToolFn] = {
        "edgar_company_facts": lambda _i: ToolOutcome("nope", True)
    }
    client = ScriptedClient(script)
    rec = Recorder()
    outcome = run_task(
        task="t", client=client, recorder=rec, registry=registry_error, limits=Limits()
    )
    assert outcome.status == "failed"
    assert any(e.payload.get("is_error") for e in of_type(rec, EventType.TOOL_RESULT))

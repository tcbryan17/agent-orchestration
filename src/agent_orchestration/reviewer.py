"""The reviewer loop (C8): critique a deliverable, then decide what happens next.

`review()` asks the reviewer agent for a verdict, and `next_step()` decides what the run does
with it (C8, implemented by Claude at the owner's request, 2026-12-02). Splitting them keeps
the termination rule a plain function you can test without any model.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from agent_orchestration.agents.specs import AgentSpec
from agent_orchestration.events import Event, EventType
from agent_orchestration.guardrails import Limits, Spend
from agent_orchestration.llm import MessagesClient, ToolParam
from agent_orchestration.loop import run_agent
from agent_orchestration.prompts import load_prompt
from agent_orchestration.recorder import Recorder
from agent_orchestration.tools.base import ToolOutcome

NextStep = Literal["ship", "revise", "ship_with_caveat", "fail", "escalate"]

CHECKS = ("sourced", "arithmetic", "in_scope", "no_betting_advice")
UNPARSEABLE = "reviewer verdict could not be parsed"


@dataclass(frozen=True)
class Verdict:
    """The reviewer's judgement. Minimal; change this if your design needs it.

    `scores` holds one 0/1 entry per check (sourced, arithmetic, in_scope, no_betting_advice).
    Approval is a plain yes/no with specific notes (option A); the checks add the signal that
    a bare "approve" hides, without a 1-5 scale a small model would score noisily.
    """

    approved: bool
    notes: str = ""
    scores: dict[str, int] = field(default_factory=dict)


def verdict_tool() -> ToolParam:
    """The reviewer's only tool: a strict schema, so the verdict is machine-readable."""
    checks = {name: {"type": "boolean"} for name in CHECKS}
    return {
        "name": "submit_verdict",
        "description": (
            "Submit your verdict on the deliverable. Call this exactly once. Set a check to "
            "false if it fails. `approved` may be true only if every check is true. Notes must "
            "be specific, for example 'paragraph 2: FY2023 revenue has no source'."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "approved": {"type": "boolean"},
                "notes": {"type": "string"},
                "checks": {
                    "type": "object",
                    "properties": checks,
                    "required": list(CHECKS),
                    "additionalProperties": False,
                },
            },
            "required": ["approved", "notes", "checks"],
            "additionalProperties": False,
        },
    }


def _parse_verdict(tool_input: dict[str, Any]) -> Verdict | None:
    """A Verdict from the tool input, or None if the shape is wrong (never raises)."""
    checks = tool_input.get("checks")
    notes = tool_input.get("notes")
    if not isinstance(tool_input.get("approved"), bool) or not isinstance(notes, str):
        return None
    if not isinstance(checks, dict) or not all(isinstance(checks.get(c), bool) for c in CHECKS):
        return None
    failed = [c for c in CHECKS if not checks[c]]
    approved = tool_input["approved"] and not failed
    if tool_input["approved"] and failed:
        notes = f"{notes} (approval withheld: failed checks: {', '.join(failed)})".strip()
    return Verdict(approved=approved, notes=notes, scores={c: int(checks[c]) for c in CHECKS})


def record_verdict(
    *,
    recorder: Recorder,
    verdict: Verdict,
    parent_id: UUID | None,
    agent: str = "reviewer",
    source: str = "model",
) -> Event:
    """Emit the REVIEW event. `Spend.from_events` counts revisions from `payload["verdict"]`."""
    label = "approve" if verdict.approved else "revise"
    return recorder.emit(
        agent=agent,
        type=EventType.REVIEW,
        text=f"{label}: {verdict.notes}" if verdict.notes else label,
        parent_id=parent_id,
        payload={
            "verdict": label,
            "notes": verdict.notes,
            "checks": {k: bool(v) for k, v in verdict.scores.items()},
            "source": source,
        },
    )


def review(
    *,
    client: MessagesClient,
    recorder: Recorder,
    reviewer: AgentSpec,
    deliverable: str,
    parent_id: UUID | None,
    findings: Sequence[str] = (),
    evidence: Sequence[str] = (),
    limits: Limits | None = None,
) -> Verdict:
    """Have the reviewer judge `deliverable` and return a Verdict (C8).

    Verdict shape (option A, approve or revise with notes, plus four boolean checks):
    sourced, arithmetic, in_scope, no_betting_advice. The verdict comes back through a
    `submit_verdict` tool with a strict schema, which is more reliable than asking for JSON
    in prose. The tool returns `stop=True`, so the loop ends without another model call.
    Rejected: a 1-5 rubric (a small model's scores are noisy and hard to calibrate).

    Fail safe: if the reviewer never calls the tool, or the input cannot be parsed, the
    verdict is not approved with notes "reviewer verdict could not be parsed". Anything
    unparseable never ships. Any false check also forces approved=False.

    The reviewer gets a fresh conversation: the deliverable (in a tag, as data) plus the
    deterministic findings under "Automated checks found:" and structured filing evidence.
    It is never told the writer
    thinks the work is correct (independence). `limits` is the run-wide cap (default Limits()).
    The reviewer's spec lists no tools (it has no registry tools); `submit_verdict` is wired
    here, for this call only.

    Guide: docs/concepts/c08-reviewer-loop.md
    Governance: NIST AI RMF MEASURE (testing before release), MANAGE; ISO/IEC 42001
    verification of outputs.
    """
    captured: list[Verdict] = []

    def dispatch(name: str, tool_input: dict[str, Any]) -> ToolOutcome:
        if name != "submit_verdict":
            return ToolOutcome(f"tool '{name}' is not allowed for this agent", is_error=True)
        parsed = _parse_verdict(tool_input) if isinstance(tool_input, dict) else None
        if parsed is None:
            return ToolOutcome("invalid verdict: check the schema and call again", is_error=True)
        captured.append(parsed)
        return ToolOutcome(content=json.dumps(tool_input, sort_keys=True), stop=True)

    safe = deliverable.replace("</deliverable", "&lt;/deliverable")
    task = f"Review this deliverable.\n\n<deliverable>\n{safe}\n</deliverable>"
    if findings:
        task += "\n\nAutomated checks found:\n" + "\n".join(f"- {f}" for f in findings)
    else:
        task += "\n\nAutomated checks found: nothing."
    if evidence:
        excerpts = "\n\n".join(evidence).replace("</filing_evidence", "&lt;/filing_evidence")
        task += f"\n\n<filing_evidence>\n{excerpts}\n</filing_evidence>"

    run_agent(
        client=client,
        recorder=recorder,
        agent=reviewer.name,
        model=reviewer.model,
        system=load_prompt(reviewer.prompt_file).text,
        task=task,
        tools=[verdict_tool()],
        dispatch=dispatch,
        limits=limits or Limits(),
        parent_id=parent_id,
        max_tokens=reviewer.max_tokens,
    )
    verdict = captured[-1] if captured else Verdict(approved=False, notes=UNPARSEABLE)
    record_verdict(recorder=recorder, verdict=verdict, parent_id=parent_id)
    return verdict


def next_step(verdict: Verdict, spent: Spend, limits: Limits) -> NextStep:
    """Decide what the run does after this verdict (C8). Always terminates.

    approved -> "ship". Not approved and room for another revision round -> "revise". At the
    revision cap -> "escalate": a person decides via C9, so nothing unreviewed is published
    automatically. If the dollar or turn budget (C7) has no room for another round
    (`turns >= max_turns` or `cost >= max_usd`), also "escalate": a revision would only be
    stopped by the guardrail anyway.

    Spend semantics: the orchestrator passes the Spend computed BEFORE it records the new
    REVIEW event, so `spent.revisions` counts EARLIER revise verdicts only. The rule is
    revise iff `spent.revisions < limits.max_revisions`. Revisions are bounded by that cap, so
    the loop always ends.

    MAX_REVISIONS_OUTCOME: what happens at the cap. Options: ship_with_caveat (the
    reader gets something, labelled; a weak draft goes out) / fail (nothing unreviewed is
    ever published; the spend is wasted) / escalate (a person decides; needs someone
    available). Default: escalate, because it is the only option that neither publishes
    unreviewed text nor throws away finished work.

    Guide: docs/concepts/c08-reviewer-loop.md
    Governance: NIST AI RMF MANAGE (risk response); ISO/IEC 42001 human oversight.
    """
    if verdict.approved:
        return "ship"
    out_of_budget = spent.turns >= limits.max_turns or spent.cost_usd >= limits.max_usd
    if spent.revisions < limits.max_revisions and not out_of_budget:
        return "revise"
    return "escalate"

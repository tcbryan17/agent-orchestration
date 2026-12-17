"""Regression checks for the fiscal-period comparison."""

from decimal import Decimal

from agent_orchestration.evals.orchestration import MISMATCHED_DRAFT, score_report, score_trace
from agent_orchestration.events import EventType
from agent_orchestration.figures import contains_value
from agent_orchestration.recorder import Recorder

CORRECT = """Synthetic revenue comparison
DraftKings | 2024-12-31 | USD 1,200,000,000 | 10-K filed 2025-02-15
Flutter | 2024-12-31 | USD 1,100,000,000 | 10-K filed 2025-03-15
DraftKings leads by USD 100,000,000.
Limits: The snapshot only includes a FY2025 figure for DraftKings.
"""


def test_report_score_checks_values_with_their_period_and_filing() -> None:
    assert score_report(CORRECT).passed
    assert not score_report(MISMATCHED_DRAFT).passed
    swapped = CORRECT.replace("2025-02-15", "OTHER").replace("2025-03-15", "2025-02-15")
    assert not score_report(swapped.replace("OTHER", "2025-03-15")).passed
    assert not score_report(CORRECT.replace("1,200,000,000", "1,500,000,000")).passed
    assert not score_report(CORRECT.replace("leads", "trails")).passed


def test_long_calculator_fraction_can_be_scored() -> None:
    assert not contains_value("0.09090909090909090909090909091", Decimal("100000000"))


def test_trace_requires_review_of_the_submitted_draft() -> None:
    recorder = Recorder()
    filing_ids = []
    for company in ("DraftKings", "Flutter"):
        call = recorder.emit(
            type=EventType.TOOL_CALL,
            agent="researcher",
            text="fetch",
            payload={"tool": "edgar_company_facts", "input": {"company": company}},
        )
        result = recorder.emit(
            type=EventType.TOOL_RESULT,
            agent="researcher",
            text="filing",
            parent_id=call.event_id,
            payload={"source": {"form": "10-K"}},
        )
        filing_ids.append(str(result.event_id))
    handoff = recorder.emit(
        type=EventType.HANDOFF,
        agent="supervisor",
        text="calculate",
        payload={"worker": "analyst", "artifact_sources": {"researcher": filing_ids}},
    )
    model = recorder.emit(
        type=EventType.MODEL_CALL, agent="analyst", text="call", parent_id=handoff.event_id
    )
    call = recorder.emit(
        type=EventType.TOOL_CALL,
        agent="analyst",
        text="calculator",
        parent_id=model.event_id,
        payload={"tool": "calculator", "input": {"expression": "1.2e9 - 1.1e9"}},
    )
    result = recorder.emit(
        type=EventType.TOOL_RESULT, agent="analyst", text="= 100,000,000", parent_id=call.event_id
    )
    recorder.emit(
        type=EventType.HANDOFF,
        agent="supervisor",
        text="write",
        payload={"worker": "writer", "artifact_sources": {"analyst": [str(result.event_id)]}},
    )
    finish = recorder.emit(
        type=EventType.TOOL_CALL,
        agent="supervisor",
        text="finish",
        payload={"tool": "finish", "input": {"report": CORRECT}},
    )
    verdict = recorder.emit(
        type=EventType.REVIEW,
        agent="reviewer",
        text="approved",
        parent_id=finish.event_id,
        payload={"source": "model", "verdict": "approve"},
    )
    recorder.emit(
        type=EventType.APPROVAL,
        agent="system",
        text="requested",
        parent_id=finish.event_id,
        payload={"status": "requested"},
    )
    assert score_trace(recorder.events).passed
    assert not score_trace(
        [
            event.model_copy(update={"parent_id": call.event_id})
            if event.event_id == verdict.event_id
            else event
            for event in recorder.events
        ]
    ).passed

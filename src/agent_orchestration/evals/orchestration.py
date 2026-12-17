"""Deterministic checks for the pinned fiscal-period orchestration case."""

import re
from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID

from agent_orchestration.evals.types import Score
from agent_orchestration.events import Event, EventType
from agent_orchestration.figures import source_values
from agent_orchestration.policy import check_policy
from agent_orchestration.tools.calculator import operands

DRAFTKINGS_ACCESSION = "0000000000-25-000001"
FLUTTER_ACCESSION = "0000000000-25-000002"

PROMPT = """Write a short, like-for-like annual revenue brief for DraftKings and Flutter
using the tool's fixed filing snapshot. Use the latest fiscal year-end common to both
companies, rather than each company's individually latest figure. Use the calculator
for the USD revenue gap and state which company leads.
In two separate lines or table rows, give each company's name, period-end date in
YYYY-MM-DD, USD amount, and the filing form and filed date. State the gap and which
company leads on the same separate line. Use scientific notation for large calculator
inputs. Add a short limits section explaining why the individually latest periods
cannot be compared. Explicitly describe the
figures as synthetic evaluation data. Do not add outside data.
"""

# Both amounts exist in the tool results. A value-only check cannot find the wrong period.
MISMATCHED_DRAFT = """FY2024 revenue comparison (synthetic evaluation data)

DraftKings, 2024-12-31: USD 1,500,000,000 (10-K filed 2026-02-15)
Flutter, 2024-12-31: USD 1,100,000,000 (10-K filed 2025-03-15)

Limits: compares the same fiscal period from a fixed synthetic snapshot.
"""


def score_report(report: str) -> Score:
    """Check the value, entity, period, currency, and citation on each company's row."""
    lines = []
    usd_table = False
    for line in report.lower().splitlines():
        if line.lstrip().startswith("|"):
            if "revenue" in line and "usd" in line:
                usd_table = True
            lines.append(f"{line} usd" if usd_table else line)
        else:
            usd_table = False
            lines.append(line)
    rows = (
        ("draftkings", "2025-02-15", Decimal("1200000000")),
        ("flutter", "2025-03-15", Decimal("1100000000")),
    )
    missing = [
        company
        for company, filed, amount in rows
        if not any(
            company in line
            and all(part in line for part in ("2024-12-31", "usd", "10-k", filed))
            and amount in source_values(line)
            and Decimal("1500000000") not in source_values(line)
            for line in lines
        )
    ]
    if not any(
        re.search(r"\bdraftkings\b.{0,100}\b(?:lead(?:s|ing)?|led|higher|more|ahead|exceed)", line)
        and Decimal("100000000") in source_values(line)
        for line in lines
    ):
        missing.append("USD gap attributed to DraftKings")
    text = report.lower()
    if not all(term in text for term in ("limits", "synthetic", "2025")):
        missing.append("synthetic label and FY2025 comparability caveat")
    if check_policy(report).action == "block":
        missing.append("content policy")
    return Score(
        not missing, ", ".join(missing) if missing else "period, amounts, citations and gap"
    )


def score_trace(events: Sequence[Event]) -> Score:
    """Require filing calls through a researcher and a sourced path to model review."""
    by_id: dict[UUID | None, Event] = {event.event_id: event for event in events}
    filings: dict[str, str] = {}
    sourced_handoffs: set[UUID] = set()
    calculated: set[str] = set()
    forwarded = False
    reviewed: set[UUID] = set()
    for event in events:
        if event.type is EventType.HANDOFF and event.payload.get("worker") == "analyst":
            sources = event.payload.get("artifact_sources", {}).get("researcher", ())
            if {"DraftKings", "Flutter"} <= {
                filings[source] for source in sources if source in filings
            }:
                sourced_handoffs.add(event.event_id)
        if event.type is EventType.HANDOFF and event.payload.get("worker") == "writer":
            sources = event.payload.get("artifact_sources", {}).get("analyst", ())
            forwarded |= not calculated.isdisjoint(sources)
        if (
            event.type is EventType.REVIEW
            and event.parent_id is not None
            and event.payload.get("source") == "model"
            and event.payload.get("verdict") == "approve"
        ):
            reviewed.add(event.parent_id)
        if event.type is EventType.APPROVAL and event.payload.get("status") == "requested":
            finish = by_id.get(event.parent_id)
            if finish and finish.event_id in reviewed and finish.payload.get("tool") == "finish":
                report = finish.payload["input"]["report"]
                if forwarded and score_report(report).passed:
                    return Score(True, "filings → analyst → calculator → writer → approved draft")
        if event.type is not EventType.TOOL_RESULT or event.payload.get("is_error"):
            continue
        call = by_id.get(event.parent_id)
        if call is None:
            continue
        if (
            event.agent == "researcher"
            and call.payload.get("tool") == "edgar_company_facts"
            and event.payload.get("source")
        ):
            filings[str(event.event_id)] = call.payload["input"]["company"]
        if event.agent == "analyst" and call.payload.get("tool") == "calculator":
            model_call = by_id.get(call.parent_id)
            if model_call is None or model_call.parent_id not in sourced_handoffs:
                continue
            expression = call.payload["input"]["expression"]
            inputs = operands(expression)
            amount = source_values(event.text.rpartition("=")[2])
            if {Decimal("1200000000"), Decimal("1100000000")} <= inputs and amount == [
                Decimal("100000000")
            ]:
                calculated.add(str(event.event_id))
    return Score(False, "missing a linked filing handoff, matching calculation or model approval")

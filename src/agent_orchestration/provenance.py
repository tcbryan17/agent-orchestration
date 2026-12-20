"""Provenance (C11): can every figure in a deliverable be traced to a tool result?"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from agent_orchestration.events import Event, EventType
from agent_orchestration.figures import extract_figures, sentence_of, source_values
from agent_orchestration.tools.calculator import operands
from agent_orchestration.tools.edgar import ANNUAL_FORMS, COMPANIES

_CONVERSION_FACTORS = frozenset(
    Decimal(n) for n in (1, 10, 100, 1_000, 1_000_000, 1_000_000_000, 1_000_000_000_000)
)


def _tool_results(events: Sequence[Event]) -> Iterator[tuple[Event, Event]]:
    calls: dict[UUID, Event] = {}
    for event in events:
        if event.type is EventType.TOOL_CALL:
            calls[event.event_id] = event
        if (
            event.type is not EventType.TOOL_RESULT
            or event.payload.get("is_error")
            or event.parent_id is None
        ):
            continue
        call = calls.get(event.parent_id)
        if call is None:
            continue
        yield call, event


def filing_evidence(events: Sequence[Event]) -> tuple[str, ...]:
    """Give review the same structured filing excerpts the researcher received."""
    return tuple(
        dict.fromkeys(
            event.text
            for call, event in _tool_results(events)
            if call.payload.get("tool") == "edgar_company_facts" and event.payload.get("source")
        )
    )


def report_filings(events: Sequence[Event], report: str) -> list[dict[str, str]]:
    """Return only SEC identifiers matching form and date in the approved text."""
    matches: dict[str, dict[str, str]] = {}
    for call, event in _tool_results(events):
        source = event.payload.get("source")
        if call.payload.get("tool") != "edgar_company_facts" or not isinstance(source, dict):
            continue
        cik = source.get("cik")
        filings = source.get("filings")
        if type(cik) is not int or cik not in COMPANIES.values() or not isinstance(filings, list):
            continue
        for filing in filings:
            if not isinstance(filing, dict):
                continue
            form, filed, accn = (filing.get(key) for key in ("form", "filed", "accn"))
            if (
                isinstance(form, str)
                and form in ANNUAL_FORMS
                and form in report
                and isinstance(filed, str)
                and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", filed)
                and filed in report
                and isinstance(accn, str)
                and re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accn)
            ):
                matches[accn] = {"cik": str(cik), "form": form, "filed": filed, "accn": accn}
    return list(matches.values())


def _evidence_values(events: Sequence[Event]) -> set[Decimal]:
    values: set[Decimal] = set()
    for call, event in _tool_results(events):
        tool = call.payload.get("tool")
        if tool == "edgar_company_facts":
            values.update(source_values(event.text))
        elif tool == "calculator":
            inputs = call.payload.get("input")
            expression = inputs.get("expression") if isinstance(inputs, dict) else None
            if not isinstance(expression, str):
                continue
            try:
                numbers = operands(expression)
            except ValueError:
                continue
            # A calculation must use earlier evidence, even if all its literals are scales.
            magnitudes = {abs(value) for value in values}
            if numbers & magnitudes and numbers <= magnitudes | _CONVERSION_FACTORS:
                values.update(source_values(event.text.rpartition("=")[2]))
    return values


@dataclass(frozen=True)
class UnsupportedClaim:
    """A claim in the report with no matching tool result. Change this if you need to."""

    claim: str
    reason: str


def check_claims(report: str, events: Sequence[Event]) -> list[UnsupportedClaim]:
    """List the figures in `report` that no tool result in `events` supports (C11).

    Evidence starts with SEC tool results. A calculator result counts if every operand
    traces to prior evidence or a conversion factor, and at least one operand traces to
    evidence. A formatted table repeats model input, so it adds no evidence.

    Matching allows rounding at the reported precision and percentages expressed as ratios.
    The reviewer still checks what the figure means, including units, company and period.
    A report with no numeric claims has no unsupported claims.

    Guide: docs/concepts/c11-audit-provenance.md
    Governance: NIST AI 600-1 information integrity and confabulation; ISO/IEC 42001 data
    provenance.
    """
    sources = list(_evidence_values(events))
    return [
        UnsupportedClaim(
            claim=sentence_of(report, f.start),
            reason=f"figure {f.raw!r} matches no tool result",
        )
        for f in extract_figures(report)
        if not f.supported_by(sources)
    ]

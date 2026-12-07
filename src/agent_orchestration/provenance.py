"""Provenance (C11): can every figure in a deliverable be traced to a tool result?"""

from collections.abc import Sequence
from dataclasses import dataclass

from agent_orchestration.events import Event, EventType
from agent_orchestration.figures import extract_figures, sentence_of, source_values

# Tools whose output counts as evidence. A `delegate_*` result is a worker's PROSE and a
# reviewer's verdict is opinion: letting either "support" a figure would let a model vouch for
# its own invention. Allowlist, not denylist: a tool added later is not evidence until added
# here (fails safe: a figure is then reported unsupported, never silently accepted).
DATA_TOOLS = frozenset({"edgar_company_facts", "calculator", "build_table"})


@dataclass(frozen=True)
class UnsupportedClaim:
    """A claim in the report with no matching tool result. Change this if you need to."""

    claim: str
    reason: str


def check_claims(report: str, events: Sequence[Event]) -> list[UnsupportedClaim]:
    """List the figures in `report` that no tool result in `events` supports (C11).

    How it works (option: match numbers at the written precision, no markup): every figure in
    the report is extracted (`figures.extract_figures`: currency, thousands commas, decimals,
    k/m/bn/tn scales, percentages; years, dates, accession numbers and tiny counts are
    skipped). The sources are every number in the text of the non-error TOOL_RESULT events
    (EDGAR, calculator and table output). A figure is supported if some source rounds, at the
    precision the figure was written, to the same value, so "$4.8bn" passes against
    4,767,698,000 and an invented "$9.9bn" does not. Percentages match either as a percent or
    as a ratio times 100. Decimal throughout, rounded half up.

    Why this way: the writer needs no special markup (a small model forgets markers), and
    checking at the written precision accepts honest rounding but rejects invented figures.
    Rejected: inline markers (depend on writer compliance) and a structured claims list (the
    prose and the list can disagree).

    Limits: it checks that a figure APPEARS in a source, not that the sentence interprets it
    fairly (the wrong year or company with a right-looking number passes), and the calculator
    echoes whatever numbers the analyst types into it. Those judgements are the reviewer's
    (C8). Only results of data tools count as sources (`DATA_TOOLS`), not worker prose. A
    report with no figures has no unsupported claims.

    Guide: docs/concepts/c11-audit-provenance.md
    Governance: NIST AI 600-1 information integrity and confabulation; ISO/IEC 42001 data
    provenance.
    """
    by_id = {e.event_id: e for e in events}

    def is_evidence(e: Event) -> bool:
        if e.type is not EventType.TOOL_RESULT or e.payload.get("is_error", False):
            return False
        call = by_id.get(e.parent_id) if e.parent_id else None
        # A result whose call is in the log must come from a data tool. A bare result with no
        # call (a unit test, or a log cut short) is taken as it is.
        return call is None or call.payload.get("tool") in DATA_TOOLS

    sources = [v for e in events if is_evidence(e) for v in source_values(e.text)]
    return [
        UnsupportedClaim(
            claim=sentence_of(report, f.start),
            reason=f"figure {f.raw!r} matches no tool result",
        )
        for f in extract_figures(report)
        if not f.supported_by(sources)
    ]

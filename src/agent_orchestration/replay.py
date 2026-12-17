"""Export a run's events to the portfolio site's replay format: `{t, who, text}`.

The site (../portfolio-site) plays a recorded run as a timeline: each entry appears `t`
milliseconds after the start, labelled `who`, with one line of `text`, and is shown as
"+3.1 s". The site renders text with `textContent`, so event text (which may quote SEC or
Companies House data) is never interpreted as HTML.

Only the steps a reader cares about are shown. Model calls and raw tool results are hidden
(a run can have dozens), but they still count: the final line totals their tokens, cost and
time, which is the "every step is traced" claim in one sentence.
"""

from collections.abc import Iterable, Sequence
from datetime import timedelta
from decimal import Decimal
from typing import TypedDict

from agent_orchestration.events import Event, EventType, TokenUsage

HIDDEN = frozenset({EventType.MODEL_CALL, EventType.TOOL_RESULT})
_RELEASE_LABELS = {
    EventType.HANDOFF: "Delegated to {worker}",
    EventType.REVIEW: "Reviewed the draft",
    EventType.APPROVAL: "Approval step",
}
_WORKERS = frozenset({"researcher", "analyst", "writer"})


class SiteEvent(TypedDict):
    t: int  # milliseconds after the run started, real time (the site shows it as "+X s")
    who: str
    text: str


def to_site_events(events: Iterable[Event]) -> list[SiteEvent]:
    """Convert one run's events to the site's timeline entries, in run order."""
    ordered = sorted(events, key=lambda e: e.seq)  # seq is the order; ts only says when
    if not ordered:
        return []

    start = ordered[0].ts
    t = 0
    out: list[SiteEvent] = []
    for event in ordered:
        # Clock skew could put a later event at an earlier time; never let the timeline
        # run backwards.
        t = max(t, (event.ts - start) // timedelta(milliseconds=1))
        if event.type in HIDDEN:
            continue
        who = "user" if event.type is EventType.RUN_STARTED else event.agent
        text = event.text
        if event.type is EventType.RUN_FINISHED:
            text = f"{event.text} · {run_summary(ordered)}"
        out.append(SiteEvent(t=t, who=who, text=text))
    return out


def to_public_site_events(events: Sequence[Event]) -> list[SiteEvent]:
    """Export fixed progress labels and the approved report from a public preset."""
    if (
        len(events) < 3
        or events[0].type is not EventType.RUN_STARTED
        or events[0].payload.get("public") is not True
        or events[-1].type is not EventType.RUN_FINISHED
        or events[-1].payload.get("status") != "finished"
    ):
        raise ValueError("public replay requires an approved public preset run")
    finish = events[-1]
    report = finish.payload.get("report")
    approval = events[-2]
    if (
        not isinstance(report, str)
        or not report.strip()
        or approval.event_id != finish.parent_id
        or approval.type is not EventType.APPROVAL
        or approval.payload.get("status") != "approved"
    ):
        raise ValueError("public replay has no approved report")

    # Present the model run's duration. A human may review the recording much later.
    completed_at = events[-3].ts
    finish = finish.model_copy(update={"ts": completed_at})
    allowed = [events[0].model_copy(update={"text": "Started the public preset run"})]
    for event in events[1:-2]:
        label = _RELEASE_LABELS.get(event.type)
        if label is None:
            continue
        worker = event.payload.get("worker")
        if event.type is EventType.HANDOFF and (
            not isinstance(worker, str) or worker not in _WORKERS
        ):
            continue
        allowed.append(
            event.model_copy(update={"text": label.format(worker=worker), "agent": "system"})
        )
    allowed.append(finish.model_copy(update={"text": report}))
    entries = to_site_events(allowed)
    # Summarize the entire run, including the model calls omitted from the public projection.
    entries[-1]["text"] = f"{report} · {run_summary([*events[:-2], finish])}"
    return entries


def run_summary(events: Sequence[Event]) -> str:
    """One line of run totals, e.g. "6 model calls · 18.4k tokens · $0.0900 · 41s"."""
    calls = sum(1 for e in events if e.type is EventType.MODEL_CALL)
    tokens = sum(_total_tokens(e.usage) for e in events if e.usage is not None)
    cost = sum((e.cost_usd for e in events if e.cost_usd is not None), Decimal(0))
    seconds = (max(e.ts for e in events) - min(e.ts for e in events)).total_seconds()
    # Rounded here, for display only; the events keep the exact Decimal.
    return f"{calls} model calls · {tokens / 1000:.1f}k tokens · ${cost:.4f} · {seconds:.0f}s"


def _total_tokens(usage: TokenUsage) -> int:
    return (
        usage.input_tokens
        + usage.output_tokens
        + usage.cache_creation_input_tokens
        + usage.cache_read_input_tokens
    )

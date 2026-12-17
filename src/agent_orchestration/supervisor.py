"""Supervisor handoff (C5): the boundary between the supervisor and a worker.

The `delegate_<worker>` and `finish` tool definitions the supervisor sees, and the handoff
itself, `delegate()` (C5, implemented by Claude at the owner's request, 2026-12-02). The
handoff is where "what does a worker know?" and "what does the supervisor get back?" are
decided, the two most important design questions in a multi-agent system.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from agent_orchestration.agents.specs import AgentSpec
from agent_orchestration.events import Event, EventType
from agent_orchestration.guardrails import Limits
from agent_orchestration.llm import MessagesClient, ToolParam
from agent_orchestration.loop import run_agent
from agent_orchestration.prompts import load_prompt
from agent_orchestration.recorder import Recorder
from agent_orchestration.tools.dispatch import ToolFn, bind
from agent_orchestration.tools.schemas import tools_for


@dataclass(frozen=True)
class Artifact:
    """A named piece of earlier work (for example the researcher's facts) passed to a worker.

    Minimal on purpose; change this if your design needs it. `source_event_ids` keeps the
    link back to the events that produced it (provenance, C11).
    """

    name: str
    content: str
    source_event_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class WorkerResult:
    """What comes back from a worker. Change this if your design needs it."""

    text: str
    source_event_ids: tuple[UUID, ...] = field(default_factory=tuple)
    stop_reason: str = "end_turn"


def supervisor_tools(specs: Mapping[str, AgentSpec] | Sequence[AgentSpec]) -> list[ToolParam]:
    """Build the supervisor's tools: one `delegate_<name>` per worker, plus `finish`.

    Each delegate tool takes a single `brief` string. Keeping the input to one string is
    deliberate: whatever the supervisor writes there is everything the worker can know
    plus the artifacts `delegate()` attaches.
    """
    items = specs.values() if isinstance(specs, Mapping) else specs
    tools: list[ToolParam] = [
        {
            "name": f"delegate_{spec.name}",
            "description": (
                f"Hand a sub-task to the {spec.name}. The {spec.name} sees only the brief "
                "you write, so include everything it needs."
            ),
            "input_schema": {
                "type": "object",
                "properties": {"brief": {"type": "string", "description": "The sub-task."}},
                "required": ["brief"],
                "additionalProperties": False,
            },
        }
        for spec in items
        if spec.name not in ("supervisor", "reviewer")
    ]
    tools.append(
        {
            "name": "finish",
            "description": "End the run with the final deliverable.",
            "input_schema": {
                "type": "object",
                "properties": {"report": {"type": "string", "description": "The deliverable."}},
                "required": ["report"],
                "additionalProperties": False,
            },
        }
    )
    return tools


def _descendants(events: Sequence[Event], root: UUID) -> set[UUID]:
    """Ids of every event below `root` in the parent_id tree (events are in seq order, so a
    parent always comes before its children and one pass is enough)."""
    found = {root}
    for e in events:
        if e.parent_id in found:
            found.add(e.event_id)
    found.discard(root)
    return found


def _artifact_block(artifact: Artifact) -> str:
    # Escape a closing tag so an artifact's text (which came from a model) cannot end its own
    # block early and pass for the brief.
    content = artifact.content.replace("</artifact", "&lt;/artifact")
    name = artifact.name.replace('"', "'")
    return f'<artifact name="{name}">\n{content}\n</artifact>'


def delegate(
    *,
    client: MessagesClient,
    recorder: Recorder,
    worker: AgentSpec,
    brief: str,
    artifacts: Sequence[Artifact],
    limits: Limits,
    parent_id: UUID | None,
    registry: Mapping[str, ToolFn] | None = None,
) -> WorkerResult:
    """Run `worker` on a sub-task and decide what crosses the boundary (C5).

    What the worker SEES (option B): the brief, then each artifact by value as an
    `<artifact name="...">` block, in a FRESH messages list (`run_agent` builds it). It never
    sees the supervisor's history. Why: least context, so lower cost and a smaller blast
    radius (an instruction injected into one worker's data cannot read the supervisor's
    conversation); artifacts by value so a small model does not re-type numbers, since
    copying is where figures get distorted. Rejected: A (brief only) makes every brief carry
    all earlier numbers, and C (full history) breaks the append-only rule, leaks context and
    costs tokens. GDPR data minimisation: only the brief and the named artifacts cross.

    What comes BACK (option C): a `WorkerResult` with the text and `source_event_ids`, the
    ids of the non-error TOOL_RESULT events the worker produced, so provenance (C11) can trace
    every figure. Rejected: the full transcript (noisy) and a bare summary (loses the source
    of each figure).

    The HANDOFF event is recorded first and the worker's events hang off it. The worker
    shares the run-wide `limits` (the budget is checked against the whole run's events), not
    a slice: unused slices waste budget and the sum is what the README promises to cap.
    `registry` holds the tool functions; the worker may call only `worker.tools` of them.

    Guide: docs/concepts/c05-supervisor-handoff.md
    Governance: NIST AI RMF MAP (context and boundaries); GDPR data minimisation (what
    personal data, such as directors' names in filings, crosses the boundary).
    """
    handoff = recorder.emit(
        agent="supervisor",
        type=EventType.HANDOFF,
        text=f"to {worker.name}: {brief[:200]}",
        parent_id=parent_id,
        payload={
            "worker": worker.name,
            "brief": brief,
            "artifacts": [artifact.name for artifact in artifacts],
            "artifact_sources": {
                artifact.name: [str(source) for source in artifact.source_event_ids]
                for artifact in artifacts
            },
        },
    )
    task = "\n\n".join([brief, *(_artifact_block(a) for a in artifacts)])
    result = run_agent(
        client=client,
        recorder=recorder,
        agent=worker.name,
        model=worker.model,
        system=load_prompt(worker.prompt_file).text,
        task=task,
        tools=tools_for(worker.tools),
        dispatch=bind(registry or {}, worker.tools),
        limits=limits,
        parent_id=handoff.event_id,
        max_tokens=worker.max_tokens,
    )
    below = _descendants(recorder.events, handoff.event_id)
    sources = tuple(
        e.event_id
        for e in recorder.events
        if e.event_id in below
        and e.type is EventType.TOOL_RESULT
        and not e.payload.get("is_error", False)
    )
    return WorkerResult(text=result.text, source_event_ids=sources, stop_reason=result.stop_reason)

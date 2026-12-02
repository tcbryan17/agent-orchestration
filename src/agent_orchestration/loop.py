"""The agent loop: one agent works on one task, calling tools until it is done (C1).

Everything around the loop is plumbing (client, recorder, dispatcher, limits). The loop is
the single most-asked question in agent interviews, so the `stop_reason` policy is written
out in `run_agent`'s docstring.
"""

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from anthropic.types import Message, MessageParam, ToolParam

from agent_orchestration.events import EventType, TokenUsage
from agent_orchestration.guardrails import Limits, PlannedCall, Spend, check_budget
from agent_orchestration.llm import MessagesClient
from agent_orchestration.pricing import cost_from_usage
from agent_orchestration.recorder import Recorder
from agent_orchestration.tools.base import ToolDispatcher, ToolOutcome
from agent_orchestration.tools.untrusted import wrap_result


@dataclass(frozen=True)
class AgentResult:
    """How one agent's run ended."""

    text: str  # the agent's final answer (or what it had when it stopped)
    stop_reason: str  # the last stop_reason, or "guardrail" if a limit stopped it
    turns: int  # model calls made
    messages: list[MessageParam]  # the full, append-only conversation


def _text_of(message: Message) -> str:
    """The text blocks of one assistant turn, joined."""
    return "".join(b.text for b in message.content if b.type == "text")


def _tool_call_text(name: str, tool_input: dict[str, Any], limit: int = 300) -> str:
    """A readable one-liner for the timeline: `name(key="value", ...)`, cut at `limit`."""
    args = ", ".join(f"{k}={json.dumps(v, default=str)}" for k, v in tool_input.items())
    text = f"{name}({args})"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _safe_dispatch(dispatch: ToolDispatcher, name: str, tool_input: dict[str, Any]) -> ToolOutcome:
    """Belt and braces: a dispatcher must not raise, but one that does must not kill the run."""
    try:
        return dispatch(name, tool_input)
    except Exception as exc:
        return ToolOutcome(content=f"tool crashed: {type(exc).__name__}", is_error=True)


def run_agent(
    *,
    client: MessagesClient,
    recorder: Recorder,
    agent: str,
    model: str,
    system: str,
    task: str,
    tools: Sequence[ToolParam],
    dispatch: ToolDispatcher,
    limits: Limits,
    parent_id: UUID | None = None,
    max_tokens: int = 2048,
) -> AgentResult:
    """Run one agent until it finishes, fails, or hits a limit (C1).

    Each pass: check the budget, call the model, record MODEL_CALL, append the assistant
    turn, then branch on `stop_reason`. The policy, chosen on purpose for every value:

      end_turn, stop_sequence   Done. Return the text.
      tool_use                  Run every tool_use block IN ORDER (sequential: a deterministic,
                                replayable trace; the tools are fast and EDGAR is throttled
                                anyway). Send ALL results back in ONE user message, each
                                matching its `tool_use_id`. If a tool sets `stop` (finish),
                                return without another model call.
      pause_turn                Resend the conversation as it is (the API's continuation
                                protocol). Bounded by the turn cap, so it cannot run forever.
      max_tokens                FAIL LOUDLY: record ERROR, return the partial text. A cut-off
                                tool_use block cannot be run, and silently continuing hides a
                                prompt or cap that is wrong; the cost stays bounded.
                                TODO(human) MAX_TOKENS: options: continue the turn / retry
                                once with a larger cap / fail. Default: fail, because a
                                public demo with a dollar cap prefers a visible failure.
      refusal                   Record ERROR and stop. Never rephrase and retry: that looks
                                like jailbreaking and hides a safety signal.
      model_context_window_exceeded, anything unknown
                                Record ERROR and stop. Unknown values must never loop.

    Rules kept: `messages` is append-only (earlier turns are never edited); tool errors go
    back to the model as `is_error` results instead of crashing the run; the budget is
    checked before every call, run-wide, from the event log; every event hangs off
    `parent_id` so the run forms a tree (MODEL_CALL under the agent's parent, TOOL_CALL and
    MESSAGE under the MODEL_CALL, TOOL_RESULT under its TOOL_CALL).

    Guide: docs/concepts/c01-agent-loop.md
    Governance: NIST AI RMF MEASURE (every step traced); EU AI Act Art. 12-style logging.
    """
    messages: list[MessageParam] = [{"role": "user", "content": task}]
    turns = 0
    last_text = ""

    def result(text: str, stop_reason: str) -> AgentResult:
        return AgentResult(text=text, stop_reason=stop_reason, turns=turns, messages=messages)

    while True:
        # Budget first, from the whole run's events (supervisor and workers share one cap).
        spent = Spend.from_events(recorder.events)
        verdict = check_budget(
            spent,
            PlannedCall(
                model=model, max_tokens=max_tokens, system=system, messages=messages, tools=tools
            ),
            limits,
        )
        if not verdict.allowed:
            recorder.emit(
                agent=agent,
                type=EventType.GUARDRAIL,
                text=f"budget guardrail stopped the run: {verdict.reason}",
                parent_id=parent_id,
                payload={"limit": "budget", "reason": verdict.reason},
            )
            return result(last_text, "guardrail")

        started = time.monotonic()
        response = client.create(
            model=model, max_tokens=max_tokens, system=system, messages=messages, tools=tools
        )
        latency_ms = round((time.monotonic() - started) * 1000)
        turns += 1

        usage = TokenUsage(
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cache_creation_input_tokens=response.usage.cache_creation_input_tokens or 0,
            cache_read_input_tokens=response.usage.cache_read_input_tokens or 0,
        )
        stop_reason = str(response.stop_reason)
        call_event = recorder.emit(
            agent=agent,
            type=EventType.MODEL_CALL,
            text=f"model call {turns} ended with {stop_reason}",
            parent_id=parent_id,
            payload={"stop_reason": stop_reason, "turn": turns},
            model=model,
            usage=usage,
            cost_usd=cost_from_usage(usage, model),
            latency_ms=latency_ms,
        )

        # Append the assistant turn exactly as returned (exclude_none drops null fields the
        # API would reject when echoed back).
        messages.append(
            {
                "role": "assistant",
                "content": cast(Any, [b.model_dump(exclude_none=True) for b in response.content]),
            }
        )
        text = _text_of(response)
        if text:
            last_text = text
            recorder.emit(
                agent=agent, type=EventType.MESSAGE, text=text, parent_id=call_event.event_id
            )

        if stop_reason in ("end_turn", "stop_sequence"):
            return result(text, stop_reason)

        if stop_reason == "tool_use":
            outcomes: list[ToolOutcome] = []
            result_blocks: list[dict[str, Any]] = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                tool_input = cast(dict[str, Any], block.input)
                call = recorder.emit(
                    agent=agent,
                    type=EventType.TOOL_CALL,
                    text=_tool_call_text(block.name, tool_input),
                    parent_id=call_event.event_id,
                    payload={"tool": block.name, "input": tool_input, "tool_use_id": block.id},
                )
                outcome = _safe_dispatch(dispatch, block.name, tool_input)
                outcomes.append(outcome)
                # Raw content in the event (provenance searches it); the model gets the
                # wrapped version below.
                recorder.emit(
                    agent=agent,
                    type=EventType.TOOL_RESULT,
                    text=outcome.content,
                    parent_id=call.event_id,
                    payload={
                        "tool_use_id": block.id,
                        "is_error": outcome.is_error,
                        "source": outcome.source,
                    },
                )
                result_block: dict[str, Any] = {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": wrap_result(outcome, tool_name=block.name),
                }
                if outcome.is_error:
                    result_block["is_error"] = True
                result_blocks.append(result_block)
            # ONE user message with every result: the API requires each tool_use to be
            # answered in the very next user turn.
            messages.append({"role": "user", "content": cast(Any, result_blocks)})
            stopper = next((o for o in outcomes if o.stop), None)
            if stopper is not None:
                return result(stopper.content, "tool_stop")
            continue

        if stop_reason == "pause_turn":
            continue

        recorder.emit(
            agent=agent,
            type=EventType.ERROR,
            text=(
                f"output cut off at max_tokens={max_tokens}"
                if stop_reason == "max_tokens"
                else f"stopped with stop_reason={stop_reason}"
            ),
            parent_id=call_event.event_id,
            payload={"stop_reason": stop_reason},
        )
        return result(text, stop_reason)

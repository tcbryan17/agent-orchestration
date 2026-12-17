"""Acceptance tests for C1, the agent loop (loop.run_agent).

The first group checks invariants every design must keep. The later tests pin the chosen
policy: `max_tokens` fails loudly, `pause_turn` resends, unknown stop reasons stop, a `stop`
outcome ends the run, and the event tree is parented as the brief says.
"""

from decimal import Decimal
from typing import Any, cast

from agent_orchestration.events import EventType
from agent_orchestration.fakes import ScriptedClient, text_reply, tool_call, tool_calls
from agent_orchestration.guardrails import Limits
from agent_orchestration.llm import MessageParam
from agent_orchestration.loop import AgentResult, run_agent
from agent_orchestration.recorder import Recorder
from agent_orchestration.tools.base import ToolOutcome

TOOLS: list[Any] = [
    {"name": "calculator", "description": "Arithmetic", "input_schema": {"type": "object"}}
]


def echo_dispatch(name: str, tool_input: dict[str, Any]) -> ToolOutcome:
    if name == "broken":
        return ToolOutcome(content="tool failed: timeout", is_error=True)
    return ToolOutcome(content=f"{name} ok")


def tool_results(message: MessageParam) -> list[dict[str, Any]]:
    """The tool_result blocks of a user message (typed once here, so tests stay readable)."""
    blocks = cast(list[dict[str, Any]], message["content"])
    return [b for b in blocks if b["type"] == "tool_result"]


def run(client: ScriptedClient, recorder: Recorder, **kw: Any) -> AgentResult:
    args: dict[str, Any] = dict(
        client=client,
        recorder=recorder,
        agent="analyst",
        model="claude-haiku-5-5",
        system="You are an analyst.",
        task="Compare revenue.",
        tools=TOOLS,
        dispatch=echo_dispatch,
        limits=Limits(),
    )
    args.update(kw)
    return run_agent(**args)


def test_end_turn_returns_the_text_after_one_call() -> None:
    client, rec = ScriptedClient([text_reply("Done.")]), Recorder()
    result = run(client, rec)

    assert result.text == "Done."
    assert result.stop_reason == "end_turn"
    assert result.turns == 1
    calls = [e for e in rec.events if e.type is EventType.MODEL_CALL]
    assert len(calls) == 1 and calls[0].cost_usd is not None and calls[0].usage is not None


def test_tool_use_result_goes_back_with_the_matching_id() -> None:
    client = ScriptedClient([tool_call("calculator", {"x": 1}, tool_id="toolu_A"), text_reply("2")])
    rec = Recorder()
    run(client, rec)

    last_user = client.requests[1].messages[-1]
    assert last_user["role"] == "user"
    results = tool_results(last_user)
    assert [r["tool_use_id"] for r in results] == ["toolu_A"]
    types = [e.type for e in rec.events]
    assert EventType.TOOL_CALL in types and EventType.TOOL_RESULT in types


def test_parallel_tool_calls_answered_in_one_message() -> None:
    reply = tool_calls([("t1", "calculator", {}), ("t2", "calculator", {})])
    client = ScriptedClient([reply, text_reply("ok")])
    run(client, Recorder())

    ids = [r["tool_use_id"] for r in tool_results(client.requests[1].messages[-1])]
    assert ids == ["t1", "t2"]


def test_tool_error_goes_back_to_the_model_and_the_run_continues() -> None:
    client = ScriptedClient([tool_call("broken", {}), text_reply("Recovered.")])
    result = run(client, Recorder())

    result_block = tool_results(client.requests[1].messages[-1])[0]
    assert result_block.get("is_error") is True
    assert result.text == "Recovered."


def test_history_is_append_only() -> None:
    client = ScriptedClient([tool_call("calculator", {}), text_reply("ok")])
    run(client, Recorder())

    first, second = client.requests[0].messages, client.requests[1].messages
    assert second[: len(first)] == first


def test_refusal_stops_without_looping() -> None:
    client = ScriptedClient([text_reply("I can't help with that.", stop_reason="refusal")])
    result = run(client, Recorder())  # a second call would exhaust the script and fail

    assert result.stop_reason == "refusal"


def test_turn_limit_is_checked_before_the_call() -> None:
    client = ScriptedClient([tool_call("calculator", {}), text_reply("never reached")])
    rec = Recorder()
    run(client, rec, limits=Limits(max_turns=1))

    assert len(client.requests) == 1
    assert any(e.type is EventType.GUARDRAIL for e in rec.events)


def test_every_event_hangs_off_the_parent() -> None:
    rec = Recorder()
    root = rec.emit(agent="supervisor", type=EventType.HANDOFF, text="to analyst")
    run(ScriptedClient([text_reply("ok")]), rec, parent_id=root.event_id)

    for event in rec.events[1:]:
        assert event.parent_id is not None


def test_max_tokens_fails_loudly_with_the_partial_text() -> None:
    client = ScriptedClient([text_reply("partial ans", stop_reason="max_tokens")])
    rec = Recorder()
    result = run(client, rec, max_tokens=64)

    assert result.stop_reason == "max_tokens" and result.text == "partial ans"
    errors = [e for e in rec.events if e.type is EventType.ERROR]
    assert len(errors) == 1 and "max_tokens=64" in errors[0].text


def test_pause_turn_resends_the_conversation_and_continues() -> None:
    client = ScriptedClient(
        [text_reply("thinking...", stop_reason="pause_turn"), text_reply("Done.")]
    )
    result = run(client, Recorder())

    assert result.text == "Done." and result.turns == 2
    # The second request carries the paused assistant turn, so the API can continue it.
    assert client.requests[1].messages[-1]["role"] == "assistant"


def test_pause_turn_cannot_loop_past_the_turn_cap() -> None:
    client = ScriptedClient([text_reply("...", stop_reason="pause_turn")] * 3)
    result = run(client, Recorder(), limits=Limits(max_turns=3))

    assert result.stop_reason == "guardrail" and result.turns == 3


def test_unknown_stop_reason_stops_with_an_error_instead_of_looping() -> None:
    reply = text_reply("hm", stop_reason="end_turn")
    object.__setattr__(reply, "stop_reason", "something_new")
    rec = Recorder()
    result = run(ScriptedClient([reply]), rec)

    assert result.stop_reason == "something_new"
    assert any(e.type is EventType.ERROR for e in rec.events)


def test_context_window_exceeded_records_an_error_and_stops() -> None:
    reply = text_reply("", stop_reason="model_context_window_exceeded")
    rec = Recorder()
    result = run(ScriptedClient([reply]), rec)

    assert result.stop_reason == "model_context_window_exceeded"
    assert any(e.type is EventType.ERROR for e in rec.events)


def test_stop_outcome_ends_the_run_without_more_tools_or_model_calls() -> None:
    called: list[str] = []

    def finishing(name: str, tool_input: dict[str, Any]) -> ToolOutcome:
        called.append(name)
        return ToolOutcome(content="submitted", stop=True)

    reply = tool_calls(
        [("toolu_F", "finish", {"report": "r"}), ("toolu_D", "delegate_writer", {"brief": "extra"})]
    )
    client = ScriptedClient([reply])
    result = run(client, Recorder(), dispatch=finishing)

    assert result.stop_reason == "tool_stop" and result.text == "submitted"
    assert len(client.requests) == 1 and called == ["finish"]
    first, skipped = tool_results(result.messages[-1])
    assert first["tool_use_id"] == "toolu_F"
    assert skipped["tool_use_id"] == "toolu_D" and skipped["is_error"]


def test_dollar_guardrail_event_records_the_limit_and_reason() -> None:
    client = ScriptedClient([text_reply("never")])
    rec = Recorder()
    result = run(client, rec, limits=Limits(max_usd=Decimal("0.000001")))

    assert result.stop_reason == "guardrail" and len(client.requests) == 0
    guard = [e for e in rec.events if e.type is EventType.GUARDRAIL]
    assert guard[0].payload["limit"] == "budget" and guard[0].payload["reason"]


def test_budget_is_run_wide_so_earlier_spend_counts() -> None:
    rec = Recorder()
    # Two cheap calls from this run already happened (another agent's, same recorder).
    run(ScriptedClient([text_reply("a")]), rec)
    run(ScriptedClient([text_reply("b")]), rec)
    client = ScriptedClient([text_reply("c")])
    result = run(client, rec, limits=Limits(max_turns=2))

    assert result.stop_reason == "guardrail" and not client.requests


def test_crashing_dispatcher_becomes_an_error_result() -> None:
    def crashing(name: str, tool_input: dict[str, Any]) -> ToolOutcome:
        raise RuntimeError("secret internals")

    client = ScriptedClient([tool_call("calculator", {}), text_reply("ok")])
    run(client, Recorder(), dispatch=crashing)

    block = tool_results(client.requests[1].messages[-1])[0]
    assert block["is_error"] is True
    assert "tool crashed: RuntimeError" in block["content"]


def test_message_events_carry_the_agents_text() -> None:
    rec = Recorder()
    run(ScriptedClient([text_reply("Final answer.")]), rec)

    messages = [e for e in rec.events if e.type is EventType.MESSAGE]
    assert [m.text for m in messages] == ["Final answer."]


def test_event_tree_parents() -> None:
    rec = Recorder()
    root = rec.emit(agent="supervisor", type=EventType.HANDOFF, text="to analyst")
    run(
        ScriptedClient([tool_call("calculator", {"x": 1}), text_reply("2")]),
        rec,
        parent_id=root.event_id,
    )
    by_id = {e.event_id: e for e in rec.events}

    for e in rec.events[1:]:
        assert e.parent_id is not None
        parent = by_id[e.parent_id]
        if e.type is EventType.MODEL_CALL:
            assert parent.event_id == root.event_id
        elif e.type in (EventType.TOOL_CALL, EventType.MESSAGE):
            assert parent.type is EventType.MODEL_CALL
        elif e.type is EventType.TOOL_RESULT:
            assert parent.type is EventType.TOOL_CALL


def test_tool_results_are_wrapped_as_untrusted_data_but_events_keep_the_raw_text() -> None:
    client = ScriptedClient([tool_call("calculator", {}), text_reply("ok")])
    rec = Recorder()
    run(client, rec)

    content = tool_results(client.requests[1].messages[-1])[0]["content"]
    assert content.startswith('<tool_result tool="calculator" status="ok"')
    raw = next(e for e in rec.events if e.type is EventType.TOOL_RESULT)
    assert raw.text == "calculator ok"

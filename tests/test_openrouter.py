"""Exercise the live adapter's HTTP contract without a key or a paid call."""

import json
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from agent_orchestration.config import settings
from agent_orchestration.events import EventType
from agent_orchestration.guardrails import Limits
from agent_orchestration.llm import OpenRouterMessages
from agent_orchestration.loop import run_agent
from agent_orchestration.recorder import Recorder
from agent_orchestration.tools.base import ToolOutcome
from agent_orchestration.tools.schemas import calculator_schema


@pytest.mark.parametrize("arguments", ['{"expression":"1 + 1"}', "{", "[]"])
def test_chat_tool_round_trip(monkeypatch: pytest.MonkeyPatch, arguments: str) -> None:
    monkeypatch.setattr(settings, "openrouter_api_key", SecretStr("test-key"))
    requests: list[dict[str, Any]] = []
    dispatched: list[str] = []
    reasoning = [{"type": "reasoning.encrypted", "data": "opaque", "index": 0}]

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-key"
        requests.append(json.loads(request.content))
        first = len(requests) == 1
        message = (
            {
                "content": None,
                "reasoning_details": reasoning,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "function": {"name": "calculator", "arguments": arguments},
                    }
                ],
            }
            if first
            else {"content": "Done."}
        )
        return httpx2.Response(
            200,
            json={
                "model": settings.default_model,
                "choices": [
                    {"finish_reason": "tool_calls" if first else "stop", "message": message}
                ],
                "usage": {
                    "prompt_tokens": 15,
                    "completion_tokens": 5,
                    "prompt_tokens_details": {"cached_tokens": 4, "cache_write_tokens": 3},
                    "cost": 0.000123,
                },
            },
        )

    def dispatch(name: str, tool_input: dict[str, Any]) -> ToolOutcome:
        dispatched.append(name)
        assert tool_input == {"expression": "1 + 1"}
        return ToolOutcome(content="2")

    recorder = Recorder()
    with httpx2.Client(transport=httpx2.MockTransport(handle)) as http:
        result = run_agent(
            client=OpenRouterMessages(http),
            recorder=recorder,
            agent="analyst",
            model=settings.default_model,
            system="Calculate.",
            task="Add one and one.",
            tools=[calculator_schema()],
            dispatch=dispatch,
            limits=Limits(),
        )

    assert result.stop_reason == "end_turn" and result.text == "Done."
    assert all(
        request["provider"]
        == {
            "zdr": True,
            "data_collection": "deny",
            "require_parameters": True,
            "sort": "price",
            "allow_fallbacks": True,
        }
        for request in requests
    )
    definition = requests[0]["tools"][0]["function"]
    assert definition["strict"] and definition["parameters"]["required"] == ["expression"]
    assert requests[0]["messages"][0] == {"role": "system", "content": "Calculate."}
    assistant, tool = requests[1]["messages"][-2:]
    assert assistant["tool_calls"][0]["id"] == tool["tool_call_id"] == "call_1"
    assert assistant["reasoning_details"] == reasoning
    assert tool["role"] == "tool"
    if arguments.startswith('{"'):
        assert dispatched == ["calculator"]
        assert "2" in tool["content"]
    else:
        assert not dispatched
        assert assistant["tool_calls"][0]["function"]["arguments"] == arguments
        assert "must be a JSON object" in tool["content"]

    calls = [event for event in recorder.events if event.type == EventType.MODEL_CALL]
    assert len(calls) == 2 and calls[0].cost_usd == Decimal("0.000123")
    assert calls[0].usage is not None and calls[0].usage.input_tokens == 8

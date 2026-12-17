"""Internal model contract and the OpenRouter Chat Completions adapter."""

import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any, Literal, NotRequired, Protocol, TypedDict

import httpx2
from pydantic import BaseModel, Field

from agent_orchestration.config import Settings, settings


class MessageParam(TypedDict):
    role: Literal["user", "assistant"]
    content: str | list[dict[str, Any]]
    reasoning_details: NotRequired[list[dict[str, Any]]]


class ToolParam(TypedDict):
    name: str
    description: str
    input_schema: dict[str, Any]
    strict: NotRequired[bool]


class TextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ToolUseBlock(BaseModel):
    type: Literal["tool_use"] = "tool_use"
    id: str
    name: str
    input: dict[str, Any]
    raw_arguments: str | None = None


class Usage(BaseModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_creation_input_tokens: int = Field(default=0, ge=0)
    cache_read_input_tokens: int = Field(default=0, ge=0)
    cost_usd: Decimal | None = Field(default=None, ge=0)


class Message(BaseModel):
    content: list[TextBlock | ToolUseBlock]
    stop_reason: str
    usage: Usage
    model: str
    reasoning_details: list[dict[str, Any]] | None = None


class MessagesClient(Protocol):
    """The provider-independent request used by the agent loop and scripted fake."""

    def create(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
    ) -> Message: ...


def _chat_history(system: str, messages: Sequence[MessageParam]) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for turn in messages:
        content = turn["content"]
        if isinstance(content, str):
            history.append({"role": turn["role"], "content": content})
        elif turn["role"] == "assistant":
            text = "".join(b["text"] for b in content if b["type"] == "text")
            calls = [
                {
                    "id": b["id"],
                    "type": "function",
                    "function": {
                        "name": b["name"],
                        "arguments": b.get("raw_arguments", json.dumps(b["input"])),
                    },
                }
                for b in content
                if b["type"] == "tool_use"
            ]
            assistant: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                assistant["tool_calls"] = calls
            if turn.get("reasoning_details"):
                assistant["reasoning_details"] = turn["reasoning_details"]
            history.append(assistant)
        else:
            history.extend(
                {"role": "tool", "tool_call_id": block["tool_use_id"], "content": block["content"]}
                for block in content
            )
    return history


def _tool_call(call: dict[str, Any]) -> ToolUseBlock:
    function = call["function"]
    raw = function["arguments"]
    try:
        arguments = json.loads(raw)
    except json.JSONDecodeError:
        arguments = None
    return ToolUseBlock(
        id=call["id"],
        name=function["name"],
        input=arguments if isinstance(arguments, dict) else {},
        raw_arguments=raw if not isinstance(arguments, dict) else None,
    )


def _chat_reply(body: dict[str, Any]) -> Message:
    if body.get("error") or not body.get("choices"):
        raise RuntimeError("OpenRouter did not return a completion")
    choice = body["choices"][0]
    turn = choice["message"]
    reason = choice.get("finish_reason")
    stop_reason = {
        "stop": "end_turn",
        "tool_calls": "tool_use",
        "length": "max_tokens",
        "content_filter": "refusal",
    }.get(reason, str(reason))
    if turn.get("refusal"):
        stop_reason = "refusal"

    content: list[TextBlock | ToolUseBlock] = []
    if text := turn.get("content") or turn.get("refusal"):
        content.append(TextBlock(text=text))
    content.extend(_tool_call(call) for call in turn.get("tool_calls") or ())

    usage = body["usage"]
    prompt = usage.get("prompt_tokens_details") or {}
    read_tokens = prompt.get("cached_tokens") or 0
    write_tokens = prompt.get("cache_write_tokens") or 0
    return Message(
        model=body["model"],
        content=content,
        stop_reason=stop_reason,
        reasoning_details=turn.get("reasoning_details"),
        usage=Usage(
            input_tokens=usage["prompt_tokens"] - read_tokens - write_tokens,
            output_tokens=usage["completion_tokens"],
            cache_read_input_tokens=read_tokens,
            cache_creation_input_tokens=write_tokens,
            cost_usd=usage.get("cost"),
        ),
    )


class OpenRouterMessages:
    """Use the OpenRouter Chat Completions endpoint without a provider SDK."""

    def __init__(self, http: httpx2.Client | None = None, *, cfg: Settings = settings) -> None:
        key = cfg.openrouter_api_key
        if key is None or not key.get_secret_value().strip():
            raise RuntimeError("OPENROUTER_API_KEY is not set; live calls need it in .env")
        self._headers = {"Authorization": f"Bearer {key.get_secret_value()}"}
        self._http = http

    def create(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str,
        messages: Sequence[MessageParam],
        tools: Sequence[ToolParam],
    ) -> Message:
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": _chat_history(system, messages),
            "provider": {
                "zdr": True,
                "data_collection": "deny",
                "require_parameters": bool(tools),
                "sort": "price",
                "allow_fallbacks": True,
            },
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool["description"],
                        "parameters": tool["input_schema"],
                        "strict": tool.get("strict", False),
                    },
                }
                for tool in tools
            ]
            payload["tool_choice"] = "auto"

        # Avoid implicit retries of a potentially billed POST. Only the caller may retry a run.
        request = self._http.post if self._http is not None else httpx2.post
        response = request(
            "https://openrouter.ai/api/v1/chat/completions",
            headers=self._headers,
            json=payload,
            timeout=90,
        )
        response.raise_for_status()
        return _chat_reply(response.json(parse_float=Decimal))

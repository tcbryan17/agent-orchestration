"""Tool dispatch: turning a model's tool call into a safe function call (C2).

`bind()` fixes the registry and the allowlist so the loop sees the narrow `ToolDispatcher`
signature from base.py.
"""

from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from agent_orchestration.tools.base import ToolDispatcher, ToolOutcome

ToolFn = Callable[[dict[str, Any]], ToolOutcome]


def dispatch(
    name: str,
    tool_input: dict[str, Any],
    *,
    registry: Mapping[str, ToolFn],
    allowed: frozenset[str],
) -> ToolOutcome:
    """Run the tool the model asked for, safely, and never raise (C2).

    The model's tool call is untrusted input, so the checks run in this order:

    1. Allowlist FIRST. A tool outside this agent's `allowed` set gets the same refusal
       whether or not it exists, so a hijacked agent cannot even probe which tools exist.
    2. Then the registry lookup ("unknown tool").
    3. Then the input must be a dict.
    4. Then the call. Any exception becomes an error outcome `"<name> failed: <Type>:
       <message>"`, the message cut to 300 characters, never a traceback (it goes back to the
       model, and tracebacks leak internals).

    Chosen options: a plain dict registry (explicit and easy to test; decorators would add
    import-time magic), a per-agent allowlist (least privilege, OWASP excessive agency), and
    failures as `is_error` outcomes so the model can correct itself instead of one typo
    killing the run. Input values are checked by each tool itself (defence in depth) because
    the `strict` schema (C3) only guarantees shape, not values. Rejected: a Pydantic model per
    tool (duplicates the JSON schema for little gain here) and raising (stops the run).

    Guide: docs/concepts/c02-tool-dispatch.md
    Governance: NIST AI RMF MANAGE; OWASP LLM excessive agency; GDPR data minimisation.
    """
    if name not in allowed:
        return ToolOutcome(content=f"tool '{name}' is not allowed for this agent", is_error=True)
    tool = registry.get(name)
    if tool is None:
        return ToolOutcome(content=f"unknown tool '{name}'", is_error=True)
    if not isinstance(tool_input, dict):
        return ToolOutcome(content=f"{name} failed: input must be a JSON object", is_error=True)
    try:
        return tool(tool_input)
    except Exception as exc:
        message = str(exc)[:300]
        return ToolOutcome(content=f"{name} failed: {type(exc).__name__}: {message}", is_error=True)


def bind(registry: Mapping[str, ToolFn], allowed: frozenset[str]) -> ToolDispatcher:
    """Fix `registry` and `allowed` so the result matches the loop's `ToolDispatcher`."""
    return partial(dispatch, registry=registry, allowed=allowed)

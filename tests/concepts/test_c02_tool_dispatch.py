"""Acceptance tests for C2, tools.dispatch.dispatch."""

from typing import Any

from agent_orchestration.tools.base import ToolOutcome
from agent_orchestration.tools.dispatch import ToolFn, dispatch


def _ok(tool_input: dict[str, Any]) -> ToolOutcome:
    return ToolOutcome(content=f"got {tool_input}")


def _boom(tool_input: dict[str, Any]) -> ToolOutcome:
    raise RuntimeError("disk on fire")


REGISTRY: dict[str, ToolFn] = {"ok": _ok, "boom": _boom, "secret": _ok}
ALLOWED = frozenset({"ok", "boom"})


def call(name: str, tool_input: dict[str, Any] | None = None) -> ToolOutcome:
    return dispatch(name, tool_input or {}, registry=REGISTRY, allowed=ALLOWED)


def test_valid_call_returns_the_tool_output() -> None:
    result = call("ok", {"a": 1})
    assert not result.is_error and "a" in result.content


def test_unknown_tool_is_an_error_outcome_not_a_raise() -> None:
    assert call("nope").is_error


def test_tool_outside_allowlist_is_an_error_outcome() -> None:
    assert call("secret").is_error


def test_tool_that_raises_becomes_an_error_with_a_message() -> None:
    result = call("boom")
    assert result.is_error and result.content


def test_allowlist_is_checked_before_existence() -> None:
    # A tool that is not allowed and a tool that does not exist look the same to the caller,
    # so a hijacked agent cannot probe which tools exist.
    assert call("secret").content.replace("secret", "X") == call("ghost").content.replace(
        "ghost", "X"
    )


def test_non_dict_input_is_an_error_outcome() -> None:
    result = dispatch("ok", "not a dict", registry=REGISTRY, allowed=ALLOWED)  # type: ignore[arg-type]
    assert result.is_error


def test_exception_message_is_truncated_and_has_no_traceback() -> None:
    def long_boom(tool_input: dict[str, Any]) -> ToolOutcome:
        raise ValueError("x" * 1000)

    result = dispatch("b", {}, registry={"b": long_boom}, allowed=frozenset({"b"}))
    assert result.is_error and "ValueError" in result.content
    assert len(result.content) < 400 and "Traceback" not in result.content

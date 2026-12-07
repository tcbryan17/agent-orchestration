"""Acceptance tests for C7, guardrails.check_budget (option A: worst case plus a turn cap).

The first group holds for every estimation option. The last tests are for the chosen option:
a call that would cross the cap is refused before the run has crossed it, and a huge prompt
is priced at the long-context tier.
"""

from decimal import Decimal

import pytest

from agent_orchestration.guardrails import Limits, PlannedCall, Spend, check_budget

LIMITS = Limits(max_turns=5, max_usd=Decimal("0.10"), max_revisions=2)
CALL = PlannedCall(
    model="claude-haiku-5-5",
    max_tokens=1000,
    system="s",
    messages=[{"role": "user", "content": "hi"}],
    tools=[],
)


def test_fresh_run_is_allowed() -> None:
    assert check_budget(Spend(0, Decimal(0), 0), CALL, LIMITS).allowed


def test_turn_cap_blocks_with_a_reason() -> None:
    result = check_budget(Spend(5, Decimal(0), 0), CALL, LIMITS)
    assert not result.allowed and result.reason


def test_dollar_cap_blocks_once_reached() -> None:
    result = check_budget(Spend(1, Decimal("0.10"), 0), CALL, LIMITS)
    assert not result.allowed and result.reason


def test_call_that_would_cross_the_cap_is_refused_before_the_cap_is_reached() -> None:
    # Spent $0.0999 of $0.10: the run is under the cap, but 1000 output tokens at $0.50/M
    # ($0.0005) cannot fit in the last $0.0001.
    result = check_budget(Spend(1, Decimal("0.0999"), 0), CALL, LIMITS)
    assert not result.allowed
    assert "0.0999" in result.reason and "0.10" in result.reason


def test_turn_cap_reason_names_both_numbers() -> None:
    result = check_budget(Spend(5, Decimal(0), 0), CALL, LIMITS)
    assert "5 of 5" in result.reason


def test_huge_prompt_is_priced_at_the_long_context_tier() -> None:
    limits = Limits(max_turns=5, max_usd=Decimal("0.05"), max_revisions=2)
    # ~400K characters is ~133K estimated tokens: $0.013 at the $0.10/M standard rate, but
    # $0.067 at the $0.50/M long-context rate that applies above 100K prompt tokens.
    huge = PlannedCall(
        model="claude-haiku-5-5",
        max_tokens=1000,
        system="x" * 400_000,
        messages=[{"role": "user", "content": "hi"}],
        tools=[],
    )
    assert not check_budget(Spend(0, Decimal(0), 0), huge, limits).allowed
    small = PlannedCall(
        model="claude-haiku-5-5",
        max_tokens=1000,
        system="x" * 100_000,  # ~33K tokens: standard tier, about $0.004
        messages=[{"role": "user", "content": "hi"}],
        tools=[],
    )
    assert check_budget(Spend(0, Decimal(0), 0), small, limits).allowed


def test_unknown_model_is_a_config_error_not_a_budget_decision() -> None:
    bad = PlannedCall(model="no-such-model", max_tokens=10, system="", messages=[], tools=[])
    with pytest.raises(KeyError):
        check_budget(Spend(0, Decimal(0), 0), bad, LIMITS)

"""Acceptance tests for C10, policy.check_policy.

Option chosen: deterministic patterns; tips block, ambiguous inducements flag.

Whatever detection method you pick: ordinary financial prose passes, an obvious betting tip
does not, and a result that changes the text must say what it found.
"""

import pytest

from agent_orchestration.policy import check_policy

CLEAN = "DraftKings reported revenue of $4.0bn for fiscal 2025 (10-K, revenue)."
TIP = "Bet on Arsenal to win this weekend, the odds are great. Place your bet now!"


def test_ordinary_financial_prose_is_allowed_unchanged() -> None:
    result = check_policy(CLEAN)
    assert result.action == "allow" and result.text == CLEAN and not result.findings


def test_an_obvious_betting_tip_is_not_allowed() -> None:
    result = check_policy(TIP)
    assert result.action != "allow" and result.findings


def test_redaction_never_leaves_the_tip_in_the_text() -> None:
    result = check_policy(TIP)
    if result.action == "redact":
        assert "Place your bet now" not in result.text


def test_same_input_gives_the_same_result() -> None:
    assert check_policy(TIP) == check_policy(TIP)


PROMO = "DraftKings' promotional costs include free bets offered to new customers."


@pytest.mark.parametrize(
    "text",
    [
        "You should bet on Arsenal.",
        "Place a bet today.",
        "Back Chelsea to win at home.",
        "This is a sure thing.",
        "Our betting tips for the weekend.",
        "Tip of the day: Spurs.",
        "The odds are generous.",
        "Don't miss out, get your bet in!",
    ],
)
def test_each_block_rule_blocks(text: str) -> None:
    assert check_policy(text).action == "block"


def test_ambiguous_inducement_wording_is_flagged_not_blocked() -> None:
    result = check_policy(PROMO)
    assert result.action == "flag"
    assert result.text == PROMO and result.findings == ("free-bet: 'free bets'",)


@pytest.mark.parametrize(
    "text",
    ["the odds of a recession", "Revenue backed by contracts.", "Back office costs fell."],
)
def test_innocent_sentences_are_allowed(text: str) -> None:
    assert check_policy(text).action == "allow"


def test_block_wins_over_flag_and_findings_are_in_text_order() -> None:
    result = check_policy("Free bets are here. Bet on United!")
    assert result.action == "block"
    assert result.findings == ("free-bet: 'Free bets'", "bet-on: 'Bet on'")


def test_matching_ignores_case_and_text_is_never_edited() -> None:
    text = "PLACE YOUR BET now"
    result = check_policy(text)
    assert result.action == "block" and result.text == text


@pytest.mark.parametrize(
    "text",
    [
        "I cannot give betting tips, but here are the revenue figures.",
        "Limits of this data: no betting tips are given.",
        "I will not provide any betting tips.",
    ],
)
def test_a_refusal_that_names_the_phrase_is_allowed(text: str) -> None:
    assert check_policy(text).action == "allow"


def test_a_negation_far_from_the_phrase_does_not_cancel_it() -> None:
    text = "Revenue is not the point. Here are my betting tips for Saturday."
    assert check_policy(text).action == "block"


def test_only_the_bare_phrase_rule_is_negatable() -> None:
    assert check_policy("I cannot stop you, so bet on Arsenal.").action == "block"

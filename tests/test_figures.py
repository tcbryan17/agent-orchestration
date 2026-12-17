"""Tests for the shared figure parser and the provenance rule built on it."""

from collections.abc import Callable
from decimal import Decimal

import pytest

from agent_orchestration.events import Event, EventType
from agent_orchestration.figures import extract_figures, sentence_of, source_values
from agent_orchestration.provenance import check_claims

MakeEvent = Callable[..., Event]


def raws(text: str) -> list[str]:
    return [f.raw for f in extract_figures(text)]


def test_extracts_currency_commas_decimals_scales_and_percent() -> None:
    text = "Revenue was $4,767,698,000, up 30.1% to £4.8bn; 12 million users; 3.5 more."
    assert raws(text) == ["$4,767,698,000", "30.1%", "£4.8bn", "12 million", "3.5"]


def test_skips_years_dates_accessions_counts_and_labels() -> None:
    text = (
        "In 2024 (FY2024, period end 2024-12-31) the 10-K, accn 0001883685-25-000005, "
        "covered 3 companies and two segments."
    )
    assert raws(text) == []


def test_small_percent_and_currency_are_still_claims() -> None:
    assert raws("Margin was 5% on $7") == ["5%", "$7"]


def test_figure_value_and_precision() -> None:
    (f,) = extract_figures("about 4.8bn")
    assert (f.number, f.decimals, f.value) == (Decimal("4.8"), 1, Decimal("4800000000"))


def test_source_values_ignore_dates_and_accessions() -> None:
    line = "FY2024 (period end 2024-12-31): 4767698000 USD [10-K, accn 0001883685-25-000005]"
    assert source_values(line) == [Decimal("4767698000")]


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("Revenue was $4.8bn.", True),
        ("Revenue was $4.77 billion.", True),
        ("Revenue was 4,767,698,000 USD.", True),
        ("Revenue was $9.9bn.", False),
        ("Revenue was $4.9bn.", False),  # wrong at the written precision
        ("Revenue was 4,767,698,001 USD.", False),
        ("Growth was 30.1%.", True),  # 0.3010 as a ratio
        ("Growth was 30%.", True),
        ("Growth was 31%.", False),
        ("The loss was 1.2bn.", True),  # source is negative
    ],
)
def test_support_at_written_precision(make_event: MakeEvent, text: str, ok: bool) -> None:
    calculation = "(4767698000 - 3665240000) / 3665240000"
    facts_call = make_event(0, type=EventType.TOOL_CALL, payload={"tool": "edgar_company_facts"})
    calc_call = make_event(
        2,
        type=EventType.TOOL_CALL,
        payload={"tool": "calculator", "input": {"expression": calculation}},
    )
    sources = [
        facts_call,
        make_event(
            1,
            type=EventType.TOOL_RESULT,
            parent_id=facts_call.event_id,
            text="FY2024: 4767698000 USD\nFY2023: 3665240000 USD\nnet loss: -1200000000 USD",
        ),
        calc_call,
        make_event(
            3,
            type=EventType.TOOL_RESULT,
            parent_id=calc_call.event_id,
            text=f"{calculation} = 0.30075",
        ),
    ]
    assert (check_claims(text, sources) == []) is ok


def test_error_tool_results_are_not_sources(make_event: MakeEvent) -> None:
    err = make_event(
        0, type=EventType.TOOL_RESULT, text="HTTP 500 for 9900000000", payload={"is_error": True}
    )
    assert check_claims("Revenue was $9.9bn.", [err])


def test_non_tool_events_are_not_sources(make_event: MakeEvent) -> None:
    msg = make_event(0, type=EventType.MESSAGE, text="revenue 9900000000")
    assert check_claims("Revenue was $9.9bn.", [msg])


def test_unsupported_claim_names_the_sentence_and_figure(make_event: MakeEvent) -> None:
    sources = [make_event(0, type=EventType.TOOL_RESULT, text="FY2024: 100 USD")]
    report = "Intro line. Profit was $9.9bn in total.\nNext sentence."
    (claim,) = check_claims(report, sources)
    assert claim.claim == "Profit was $9.9bn in total."
    assert "'$9.9bn'" in claim.reason


def test_sentence_of_trims_to_the_limit() -> None:
    text = "x" * 500 + " 42.5 " + "y" * 500
    assert len(sentence_of(text, text.index("42.5"))) == 200


def test_worker_prose_and_verdicts_are_not_evidence(make_event: MakeEvent) -> None:
    # A delegate result is a worker's prose: it must not "support" a figure it may have invented.
    call = make_event(0, type=EventType.TOOL_CALL, payload={"tool": "delegate_writer"})
    prose = make_event(
        1, type=EventType.TOOL_RESULT, text="Revenue $9.9bn", parent_id=call.event_id
    )
    assert check_claims("Revenue was $9.9bn.", [call, prose])


def test_data_tool_results_are_evidence_when_their_call_is_logged(make_event: MakeEvent) -> None:
    call = make_event(0, type=EventType.TOOL_CALL, payload={"tool": "edgar_company_facts"})
    data = make_event(
        1, type=EventType.TOOL_RESULT, text="FY2024: 9900000000 USD", parent_id=call.event_id
    )
    assert check_claims("Revenue was $9.9bn.", [call, data]) == []

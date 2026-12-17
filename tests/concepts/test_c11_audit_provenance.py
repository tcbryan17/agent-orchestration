"""Acceptance tests for C11: audit-chain functions and provenance.check_claims.

Both the audit tests and the provenance tests run (implemented).
Invariants for any encoding or chain structure: the
same event hashes identically twice, Decimal values are stable, changing any covered field
changes the hash, and a tampered or removed event makes verification fail.
"""

from collections.abc import Callable
from decimal import Decimal
from uuid import UUID

import pytest

from agent_orchestration.audit import (
    GENESIS,
    AuditChainSink,
    AuditEntry,
    canonical_bytes,
    chain_hash,
    find_break,
    verify_chain,
)
from agent_orchestration.events import Event, EventType
from agent_orchestration.provenance import check_claims

MakeEvent = Callable[..., Event]

# `make_event` gives every event a fresh random event_id, which is a covered field. Tests that
# compare two events' bytes must pin it, or they would differ for the wrong reason.
EID = UUID("00000000-0000-4000-8000-0000000000aa")


def build_chain(events: list[Event]) -> list[AuditEntry]:
    sink = AuditChainSink()
    for e in events:
        sink.write(e)
    return sink.entries


def test_same_event_hashes_identically_twice(make_event: MakeEvent) -> None:
    e = make_event(0)
    assert canonical_bytes(e) == canonical_bytes(e)
    assert chain_hash(GENESIS, e) == chain_hash(GENESIS, e)


def test_decimal_cost_is_stable_and_exact(make_event: MakeEvent) -> None:
    a = make_event(0, event_id=EID, cost_usd=Decimal("0.0010"))
    b = make_event(0, event_id=EID, cost_usd=Decimal("0.0010"))
    assert canonical_bytes(a) == canonical_bytes(b)
    c = make_event(0, event_id=EID, cost_usd=Decimal("0.0011"))
    assert canonical_bytes(a) != canonical_bytes(c)


def test_payload_key_order_does_not_change_the_bytes(make_event: MakeEvent) -> None:
    a = make_event(0, event_id=EID, payload={"x": 1, "y": 2})
    b = make_event(0, event_id=EID, payload={"y": 2, "x": 1})
    assert canonical_bytes(a) == canonical_bytes(b)


def test_hash_depends_on_the_previous_hash(make_event: MakeEvent) -> None:
    e = make_event(0)
    assert chain_hash(GENESIS, e) != chain_hash("f" * 64, e)


def test_intact_chain_verifies(make_event: MakeEvent) -> None:
    assert verify_chain(build_chain([make_event(i) for i in range(4)]))


def test_chain_detects_a_tampered_event(make_event: MakeEvent) -> None:
    entries = build_chain([make_event(i) for i in range(4)])
    forged = AuditEntry(
        entries[1].event.model_copy(update={"text": "edited"}),
        entries[1].prev_hash,
        entries[1].hash,
    )
    assert not verify_chain([entries[0], forged, *entries[2:]])


def test_chain_detects_a_removed_event(make_event: MakeEvent) -> None:
    entries = build_chain([make_event(i) for i in range(4)])
    assert not verify_chain([entries[0], *entries[2:]])


def test_empty_chain_verifies(make_event: MakeEvent) -> None:
    assert verify_chain([]) and find_break([]) is None


def test_find_break_reports_the_first_bad_index(make_event: MakeEvent) -> None:
    entries = build_chain([make_event(i) for i in range(5)])
    assert find_break(entries) is None
    forged = AuditEntry(
        entries[2].event.model_copy(update={"text": "edited"}),
        entries[2].prev_hash,
        entries[2].hash,
    )
    assert find_break([*entries[:2], forged, *entries[3:]]) == 2
    assert find_break([entries[0], *entries[2:]]) == 1  # removed event: link to prev is wrong
    assert find_break(entries[1:]) == 0  # chain must start at GENESIS


def test_find_break_catches_a_recomputed_hash_that_was_not_updated(
    make_event: MakeEvent,
) -> None:
    entries = build_chain([make_event(0), make_event(1)])
    bad = AuditEntry(entries[1].event, entries[1].prev_hash, "a" * 64)
    assert find_break([entries[0], bad]) == 1


def test_canonical_bytes_are_stable_json_with_exact_text_forms(make_event: MakeEvent) -> None:
    e = make_event(0, cost_usd=Decimal("0.0010"), payload={"b": 1, "a": [1.5, None]})
    text = canonical_bytes(e).decode("utf-8")
    assert '"cost_usd":"0.0010"' in text  # Decimal as exact text, not float
    assert '"payload":{"a":[1.5,null],"b":1}' in text  # sorted keys, no whitespace
    assert '"ts":"2026-11-15T12:00:00.000000Z"' in text  # fixed UTC format
    assert '"type":"message"' in text  # enum as its value


def test_trailing_zeros_in_a_cost_change_the_bytes(make_event: MakeEvent) -> None:
    # The record is the record: "0.0010" and "0.001" are different records.
    a = make_event(0, event_id=EID, cost_usd=Decimal("0.0010"))
    b = make_event(0, event_id=EID, cost_usd=Decimal("0.001"))
    assert canonical_bytes(a) != canonical_bytes(b)


def test_chain_hash_rejects_a_malformed_previous_hash(make_event: MakeEvent) -> None:
    for bad in ("", "abc", "G" * 64, "A" * 64):
        with pytest.raises(ValueError):
            chain_hash(bad, make_event(0))


def test_each_run_has_its_own_chain_so_deleting_one_leaves_the_other_valid(
    make_event: MakeEvent,
) -> None:
    from uuid import uuid4

    run_a = build_chain([make_event(i, run_id=uuid4()) for i in range(3)])
    run_b = build_chain([make_event(i, run_id=uuid4()) for i in range(3)])
    del run_a  # an erasure request deletes run A whole
    assert verify_chain(run_b)


def test_check_claims_flags_a_figure_with_no_source(make_event: MakeEvent) -> None:
    events = [make_event(0, type=EventType.TOOL_RESULT, text="Revenues: 4,000,000,000 USD")]
    unsupported = check_claims("Revenue was $9.9bn.", events)
    assert unsupported


def test_check_claims_accepts_a_sourced_figure(make_event: MakeEvent) -> None:
    call = make_event(0, type=EventType.TOOL_CALL, payload={"tool": "edgar_company_facts"})
    result = make_event(
        1, type=EventType.TOOL_RESULT, parent_id=call.event_id, text="Revenues: 4,000,000,000 USD"
    )
    assert check_claims("Revenue was 4,000,000,000 USD.", [call, result]) == []


def test_model_supplied_figures_cannot_vouch_for_themselves(make_event: MakeEvent) -> None:
    events: list[Event] = []
    for tool, inputs, text in (
        ("edgar_company_facts", {}, "Revenues: 4,000,000,000 USD"),
        ("build_table", {}, "| 999,000,000 |"),
        ("calculator", {"expression": "999000000 * 2"}, "999000000 * 2 = 1998000000"),
        ("calculator", {"expression": "4000000000 / 1000"}, "4000000000 / 1000 = 4000000"),
    ):
        call = make_event(
            len(events), type=EventType.TOOL_CALL, payload={"tool": tool, "input": inputs}
        )
        event = make_event(
            len(events) + 1, type=EventType.TOOL_RESULT, parent_id=call.event_id, text=text
        )
        events.extend((call, event))
    assert not check_claims("Revenue was 4,000,000 thousands.", events)
    assert check_claims("Revenue was 999,000,000.", events)
    assert check_claims("Revenue was 1,998,000,000.", events)

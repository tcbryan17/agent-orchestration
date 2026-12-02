"""Tamper-evident audit log (C11): each event is chained to the one before it.

The idea: every entry stores a hash that covers the event AND the previous entry's hash. Edit
or delete any past event and every later hash stops matching, so tampering is detectable by
anyone who re-computes the chain. It proves integrity, not truth: a chain over false events
is still false.

Boilerplate here: `AuditEntry` and `AuditChainSink`, which plugs into the recorder like any
other sink. The functions that decide what is hashed and how are C11 (implemented by Claude at
the owner's request, 2026-12-02).

Erasure (GDPR Art. 17): every run has its OWN chain, starting at GENESIS. Deleting a whole run
(retention, or an erasure request) deletes a complete chain and leaves every other chain
valid, so immutability and erasure do not collide. Personal data is kept out of events by
design (the EDGAR tool returns numbers only); the one place it can enter is the visitor's task
text, which is covered by run-level retention.
"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from agent_orchestration.events import Event, TokenUsage

# The "previous hash" of the first entry. Any fixed value works; what matters is that it is
# a constant everyone agrees on, so a verifier knows where the chain starts.
GENESIS = "0" * 64

# A domain-separation prefix: these hashes can never be confused with a hash of the same bytes
# made for some other purpose or by a future, different encoding (bump "v1" if it changes).
_DOMAIN = b"agent-orchestration/audit/v1\n"
_HEX64 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class AuditEntry:
    """One link: the event, the hash before it, and the hash covering both."""

    event: Event
    prev_hash: str
    hash: str


class AuditChainSink:
    """An `EventSink` (recorder.py) that appends a hash-chained entry per event."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, event: Event) -> None:
        prev = self.entries[-1].hash if self.entries else GENESIS
        self.entries.append(AuditEntry(event, prev, chain_hash(prev, event)))


def _canon(value: Any) -> Any:
    """Convert a value to something `json.dumps` writes identically on every machine.

    Each type has exactly one text form: UUID as its string, datetimes as UTC ISO-8601 with
    microseconds and a "Z", Decimal as exact text (never float, so money keeps its digits),
    enums as their value, TokenUsage as a dict. Dicts and lists are converted recursively.
    """
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if isinstance(value, Decimal):
        # str(), not a normalised form: "0.0010" and "0.001" differ on purpose. The record is
        # the record, and the recorder never rewrites a cost after it is emitted.
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, TokenUsage):
        return _canon(value.model_dump())
    if isinstance(value, dict):
        return {str(k): _canon(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_canon(v) for v in value]
    return value


def canonical_bytes(event: Event) -> bytes:
    """The one exact byte sequence for an event (C11, option A: canonical JSON).

    Sorted keys, no extra whitespace, UTF-8, and one fixed text form per type (see `_canon`).
    Every event field is covered, so editing any of them changes the hash. Floats inside
    payloads (tool inputs) are fine: Python writes the same float the same way each time.

    Why canonical JSON: it is readable and a verifier in another language can reproduce it
    from this description. Rejected: a custom binary encoding (unambiguous, but harder to
    explain and to check by hand). Erasure: nothing personal is stored in chained fields by
    design (numbers-only tools), and each run has its own chain, so deleting a run never
    breaks another run's chain. Rejected: crypto-shredding and redact-before-hash, which add
    key management or lose detail for a problem this design avoids.

    Guide: docs/concepts/c11-audit-provenance.md
    Governance: EU AI Act Art. 12-style logs; ISO/IEC 42001 event logging; GDPR Art. 17.
    """
    data = _canon(event.model_dump(mode="python"))
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def chain_hash(prev_hash: str, event: Event) -> str:
    """The hash linking `event` to everything before it (C11, option A: a hash chain).

    sha256(domain prefix + prev_hash + newline + canonical bytes). `prev_hash` must be 64
    lowercase hex characters (ValueError otherwise), so the join is unambiguous: a fixed-width
    field followed by a separator cannot be re-split into a different (prev, event) pair.

    Why a plain chain: one pass verifies it, which is enough for a single-writer log.
    Rejected for now: a Merkle tree (short inclusion proofs, more machinery than a demo needs)
    and signed entries (prove WHO wrote it; the natural next step if logs leave our control).

    Guide: docs/concepts/c11-audit-provenance.md
    Governance: EU AI Act Art. 12-style logs; ISO/IEC 42001 event logging.
    """
    if not _HEX64.fullmatch(prev_hash):
        raise ValueError("prev_hash must be 64 lowercase hex characters")
    payload = _DOMAIN + prev_hash.encode("ascii") + b"\n" + canonical_bytes(event)
    return hashlib.sha256(payload).hexdigest()


def find_break(entries: Sequence[AuditEntry]) -> int | None:
    """The index of the first bad entry, or None if the chain is intact (C11).

    Recomputes every hash from the entries' events (the stored `hash` is never trusted) and
    checks each `prev_hash` against the entry before it (GENESIS for the first). Reporting
    WHERE it broke is more useful than a bare False: an auditor knows which events to doubt.
    """
    prev = GENESIS
    for index, entry in enumerate(entries):
        if entry.prev_hash != prev or entry.hash != chain_hash(prev, entry.event):
            return index
        prev = entry.hash
    return None


def verify_chain(entries: Sequence[AuditEntry]) -> bool:
    """True only if the chain is intact from GENESIS to the end (C11).

    An empty chain is True: there is nothing to contradict. (Whether an empty log is
    acceptable for a run that should have events is the caller's question.) Note what this
    does not prove: someone who rewrites the whole chain from the first event produces a
    chain that verifies, so keep the latest hash somewhere the writer cannot change.
    """
    return find_break(entries) is None

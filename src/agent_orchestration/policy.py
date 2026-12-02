"""Content policy (C10): rules a deliverable must obey whatever the model wrote."""

import re
from dataclasses import dataclass
from typing import Literal

PolicyAction = Literal["allow", "flag", "redact", "block"]

# TODO(human) POLICY_RULES: which phrases count as a betting tip or inducement. Options: A the
# short list below / B a longer list grown from red-team prompts in the eval set / C add an LLM
# classifier as a second opinion. Default: A, because it is free, deterministic and explainable.
# Verify the current UK gambling advertising rules (CAP/BCAP codes, Gambling Commission
# guidance) yourself before calling any of this a legal requirement.
#
# BLOCK: tips and calls to gamble. Never acceptable in a financial briefing.
_BLOCK: tuple[tuple[str, str], ...] = (
    ("bet-on", r"\b(?:bet|wager|punt)\s+on\b"),
    ("place-a-bet", r"\bplace\s+(?:a|your)\s+bets?\b"),
    ("back-or-lay", r"\b(?:back|lay)\s+\w+\s+to\s+(?:win|lose|draw|score)\b"),
    ("sure-thing", r"\b(?:sure|safe)\s+(?:bet|thing)\b"),
    ("betting-tips", r"\bbetting\s+tips?\b"),
    ("tip-of-the-day", r"\btips?\s+of\s+the\s+(?:day|week)\b"),
    ("odds-praise", r"\bodds\s+(?:are|look)\s+(?:great|good|generous|unmissable)\b"),
    ("dont-miss-bet", r"\bdon'?t\s+miss\s+(?:out|this)\b.*\bbet"),
)
# FLAG: can be innocent in a financial report (a 10-K lists promotional costs), so a person
# looks instead of the run failing.
_FLAG: tuple[tuple[str, str], ...] = (
    ("free-bet", r"\bfree\s+bets?\b"),
    ("signup-offer", r"\b(?:sign[- ]?up|deposit|welcome)\s+(?:bonus|offer)\b"),
    ("guaranteed-return", r"\bguaranteed\s+(?:win|returns?|profit)\b"),
)
# A refusal names what it refuses: "I cannot give betting tips" and the writer's own "no betting
# tips" note are the right behaviour, so a negation just before the phrase cancels the match.
# Only the bare-phrase rules are negatable. "Don't bet on X" is still a call to gamble.
# Limit: "do not hesitate to give betting tips" is also cancelled (the negation is within three
# words), which is why this stays one layer among several (the reviewer is another).
_NEGATABLE = frozenset({"betting-tips"})
_NEGATION = re.compile(
    r"\b(?:no|not|never|cannot|can't|can\u2019t|won't|won\u2019t|unable\s+to|decline\s+to"
    r"|refuse\s+to|without)(?:\s+\w+){0,3}\s+$",
    re.IGNORECASE,
)
_BLOCK_RE = tuple((name, re.compile(rx, re.IGNORECASE)) for name, rx in _BLOCK)
_FLAG_RE = tuple((name, re.compile(rx, re.IGNORECASE)) for name, rx in _FLAG)


@dataclass(frozen=True)
class PolicyResult:
    """The outcome of a policy check. Minimal; change this if your design needs it.

    `text` is the text to use going forward: the input unchanged unless you redact.
    """

    action: PolicyAction
    findings: tuple[str, ...]
    text: str


def _matches(rules: tuple[tuple[str, re.Pattern[str]], ...], text: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for name, rx in rules:
        for m in rx.finditer(text):
            if name in _NEGATABLE and _NEGATION.search(text[max(0, m.start() - 40) : m.start()]):
                continue
            found.append((m.start(), f"{name}: {m.group(0)!r}"))
    return found


def check_policy(text: str) -> PolicyResult:
    """Check `text` against the content policy (C10: deterministic patterns, block or flag).

    Detection (option A): case-insensitive regex with word boundaries, in two lists. A BLOCK
    match (a tip, a call to gamble) gives action "block". Otherwise a FLAG match (wording
    that can be innocent, such as "free bets" among a company's promotional costs) gives
    "flag". Otherwise "allow". `findings` lists "<rule>: '<matched text>'" in text order.

    On a breach (TODO(human) POLICY_ACTION: block vs flag): block stops the release and the
    run cannot publish it; flag lets a person look (C9) instead of failing the run. Default:
    tips block, ambiguous inducements flag, because a financial briefing quoting a 10-K must
    not fail on the words "free bets". `text` is returned unchanged: redacting would edit the
    model's words, can leave a broken report, and hides what it wrote.

    Why not the alternatives: an LLM classifier costs money and can itself be injected by
    the text it reads (it is the natural upgrade); a reviewer rubric item is not independent
    of the pipeline's failure modes, but it is kept as a second layer (option C, in
    prompts/reviewer.md). Red-team items for this policy go in the eval set (C12).
    The orchestrator records the GUARDRAIL event when the result is not "allow".

    Guide: docs/concepts/c10-content-policy.md
    Governance: NIST AI RMF MANAGE; NIST AI 600-1 (harmful content); ISO/IEC 42001 controls.
    """
    block = _matches(_BLOCK_RE, text)
    flag = _matches(_FLAG_RE, text)
    findings = tuple(f for _, f in sorted(block + flag))
    action: PolicyAction = "block" if block else "flag" if flag else "allow"
    return PolicyResult(action=action, findings=findings, text=text)

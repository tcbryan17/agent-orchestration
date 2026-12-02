"""Run limits: turns, dollars and reviewer revisions, checked BEFORE each model call.

The limit values, a running total built from the event log, the description of the call
about to be made, and the decision itself, `check_budget()` (C7).
"""

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from anthropic.types import MessageParam, ToolParam

from agent_orchestration.events import Event, EventType, TokenUsage
from agent_orchestration.pricing import cost_from_usage


@dataclass(frozen=True)
class Limits:
    """Hard caps for one run. The README promises a cap on turns and dollars."""

    # TODO(human) LIMITS: how much risk per run. Options: tight (10 turns, $0.10) / balanced
    # (30 turns, $0.50) / loose (60 turns, $2). Default: balanced, because a supervisor run
    # uses roughly 15-25 model calls; tune after evals.
    max_turns: int = 30
    max_usd: Decimal = Decimal("0.50")
    max_revisions: int = 2


@dataclass(frozen=True)
class Spend:
    """What a run has used so far, derived from its events (the log is the source of truth)."""

    turns: int
    cost_usd: Decimal
    revisions: int

    @classmethod
    def from_events(cls, events: Sequence[Event]) -> "Spend":
        """Count model calls, sum their exact cost, and count reviewer "revise" verdicts."""
        return cls(
            turns=sum(1 for e in events if e.type is EventType.MODEL_CALL),
            cost_usd=sum((e.cost_usd for e in events if e.cost_usd is not None), Decimal(0)),
            revisions=sum(
                1
                for e in events
                if e.type is EventType.REVIEW and e.payload.get("verdict") == "revise"
            ),
        )


@dataclass(frozen=True)
class PlannedCall:
    """The request about to be sent. Holds everything any estimation option could need."""

    model: str
    max_tokens: int
    system: str
    messages: Sequence[MessageParam]
    tools: Sequence[ToolParam]


@dataclass(frozen=True)
class GuardrailResult:
    """`allowed=False` stops the run; `reason` goes into a GUARDRAIL event."""

    allowed: bool
    reason: str = ""


def check_budget(spent: Spend, next_call: PlannedCall, limits: Limits) -> GuardrailResult:
    """Decide whether the next model call may run (C7). Option A: worst case, plus a turn cap.

    Called by run_agent() BEFORE every API call. Three checks, cheapest first:

    1. Turn cap: `spent.turns >= limits.max_turns` denies.
    2. Dollar cap already reached: `spent.cost_usd >= limits.max_usd` denies.
    3. Worst case for the next call: price the prompt as if every estimated token were input
       and the reply used all of `max_tokens`. If spent plus that worst case would cross the
       cap, deny. So the cap is never overshot (option C can overshoot by one call).

    The prompt size is estimated without an API call as `len(json) / 3` tokens. English is
    about 4 characters per token, so dividing by 3 deliberately overestimates: a wrong guess
    then costs a slightly early stop, never an overspend. `pricing.cost_from_usage` already
    switches to the long-context rate above 100K prompt tokens, so a huge prompt is priced at
    the higher tier. An unknown model raises KeyError: that is a config error, not a budget
    decision, so it is allowed to propagate.

    Run-wide, not sliced: every agent checks the same `Spend` built from the whole run's
    events against the same limits. A breach STOPS the run (the loop records a GUARDRAIL
    event); it does not ask a human to lift the cap, because lifting caps mid-run is how caps
    erode. Rejected: B (count_tokens) adds a network call per turn for a small gain; C
    (post-hoc only) can overshoot; per-agent slices waste unused budget and the sum is what
    matters.

    TODO(human) LIMITS lives on `Limits`; this function only enforces whatever it is given.

    Guide: docs/concepts/c07-budget-guardrails.md
    Governance: NIST AI RMF MANAGE (risk treatment); GOVERN (stated risk tolerance).
    """
    if spent.turns >= limits.max_turns:
        return GuardrailResult(
            False, f"turn cap reached: {spent.turns} of {limits.max_turns} model calls"
        )
    if spent.cost_usd >= limits.max_usd:
        return GuardrailResult(
            False, f"dollar cap reached: spent ${spent.cost_usd} of ${limits.max_usd}"
        )

    prompt_json = json.dumps(
        [next_call.system, list(next_call.messages), list(next_call.tools)], default=str
    )
    estimated_prompt_tokens = math.ceil(len(prompt_json) / 3)
    worst_case = cost_from_usage(
        TokenUsage(input_tokens=estimated_prompt_tokens, output_tokens=next_call.max_tokens),
        next_call.model,
    )
    if spent.cost_usd + worst_case > limits.max_usd:
        return GuardrailResult(
            False,
            f"next call could cost up to ${worst_case} (about {estimated_prompt_tokens} prompt "
            f"tokens plus {next_call.max_tokens} output); with ${spent.cost_usd} spent that "
            f"would pass the ${limits.max_usd} cap",
        )
    return GuardrailResult(True)

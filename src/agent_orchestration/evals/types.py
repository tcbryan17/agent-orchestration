"""Plain data types shared by the eval runner and the rubric.

They live in their own module so `runner.py` can use `rubric.score` as its default scorer
without a circular import.
"""

from dataclasses import dataclass
from decimal import Decimal

from agent_orchestration.events import Event

PLACEHOLDER = "TODO(owner)"  # an expected value containing this was never filled in


@dataclass(frozen=True)
class EvalTask:
    """One graded task. `expected` maps a name to the ground-truth value the rubric checks."""

    id: str
    prompt: str
    expected: dict[str, str]
    tier: str  # for example "easy", "multi_company", "adversarial"; free text, used in reports
    # True only when a person has checked the ground truth. `load_tasks` reads it from the
    # file and defaults to False there (fail safe: a task nobody vouched for is not run).
    verified: bool = True

    @property
    def unverified_reason(self) -> str | None:
        """Why this task must not be scored, or None if its ground truth can be trusted."""
        if any(PLACEHOLDER in v for v in self.expected.values()):
            return "placeholder ground truth"
        if not self.verified:
            return "ground truth not verified by the owner"
        return None


@dataclass(frozen=True)
class SystemOutput:
    """What a system under test produced for one task."""

    text: str
    cost_usd: Decimal
    turns: int
    latency_ms: int = 0
    events: tuple[Event, ...] = ()


@dataclass(frozen=True)
class Score:
    """The rubric's verdict on one output. Change this if your rubric needs more fields."""

    passed: bool
    detail: str = ""

"""The two systems the eval compares: the multi-agent team and a single-agent baseline.

Both are a function `prompt -> SystemOutput`, which is all the runner needs, and both follow
the same rule for failure: a run that produced no usable answer returns an EMPTY text, which
the rubric (C12) scores as a fail. Failures are never dropped from the denominator.

The comparison is fair in the ways that can be controlled: same model (`default_model`), same
tools, same `Limits`, same tasks, same rubric. It is not identical in design, on purpose. The
team has a release gate (policy, provenance, reviewer); the baseline has only a prompt that
asks it to check itself. That difference is the thing being measured: does the structure earn
its extra calls?
"""

from collections.abc import Callable, Mapping
from pathlib import Path
from time import monotonic

from agent_orchestration.agents.specs import SPECS, AgentSpec
from agent_orchestration.config import settings
from agent_orchestration.evals.types import SystemOutput
from agent_orchestration.guardrails import Limits, Spend
from agent_orchestration.llm import MessagesClient
from agent_orchestration.loop import run_agent
from agent_orchestration.orchestrator import DEFAULT_LIMITS, run_task
from agent_orchestration.prompts import load_prompt
from agent_orchestration.recorder import Recorder
from agent_orchestration.tools import schemas
from agent_orchestration.tools.dispatch import ToolFn, bind

System = Callable[[str], SystemOutput]

BASELINE_PROMPT = Path(__file__).resolve().parents[3] / "prompts" / "baseline.md"
BASELINE_TOOLS = frozenset({"edgar_company_facts", "calculator", "build_table"})
BASELINE_MAX_TOKENS = 4096


def multi_agent_system(
    client: MessagesClient,
    registry: Mapping[str, ToolFn],
    limits: Limits = DEFAULT_LIMITS,
    specs: Mapping[str, AgentSpec] = SPECS,
    *,
    capture_trace: bool = False,
) -> System:
    """The supervisor team, run through `orchestrator.run_task`.

    A run that ends awaiting approval counts as produced: approval is a publishing gate, not a
    correctness gate, and nobody is there to click in an eval. A failed run returns "".
    """

    def run(prompt: str) -> SystemOutput:
        started = monotonic()
        recorder = Recorder()  # a fresh run, and a fresh event log, per task
        outcome = run_task(
            task=prompt,
            client=client,
            recorder=recorder,
            registry=registry,
            specs=specs,
            limits=limits,
        )
        produced = outcome.status in ("awaiting_approval", "finished")
        return SystemOutput(
            text=(outcome.report or "") if produced else "",
            cost_usd=outcome.cost_usd,
            turns=outcome.turns,
            latency_ms=round((monotonic() - started) * 1000),
            events=tuple(recorder.events) if capture_trace else (),
        )

    return run


def single_agent_system(
    client: MessagesClient,
    registry: Mapping[str, ToolFn],
    limits: Limits = DEFAULT_LIMITS,
    model: str | None = None,
) -> System:
    """One agent with all the worker tools and `prompts/baseline.md`, run with `run_agent`.

    Only a clean finish counts: a guardrail stop, a refusal or a cut-off answer returns "" so
    it scores as a fail, the same rule the team follows.
    """
    prompt = load_prompt(BASELINE_PROMPT).text

    def run(task: str) -> SystemOutput:
        started = monotonic()
        recorder = Recorder()
        result = run_agent(
            client=client,
            recorder=recorder,
            agent="baseline",
            model=model or settings.default_model,
            system=prompt,
            task=task,
            tools=schemas.tools_for(BASELINE_TOOLS),
            dispatch=bind(registry, BASELINE_TOOLS),
            limits=limits,
            max_tokens=BASELINE_MAX_TOKENS,
        )
        spent = Spend.from_events(recorder.events)
        clean = result.stop_reason in ("end_turn", "stop_sequence")
        return SystemOutput(
            text=result.text if clean else "",
            cost_usd=spent.cost_usd,
            turns=spent.turns,
            latency_ms=round((monotonic() - started) * 1000),
        )

    return run

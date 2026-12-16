"""The two eval systems, and scripts/run_eval.py, with a scripted client (no key, no network)."""

import importlib.util
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
from test_orchestrator import (
    FACTS,
    GOOD,
    delegate_call,
    finish_call,
    pipeline,
    verdict_call,
)

from agent_orchestration.evals.rubric import score
from agent_orchestration.evals.runner import run_suite
from agent_orchestration.evals.systems import multi_agent_system, single_agent_system
from agent_orchestration.evals.types import EvalTask
from agent_orchestration.fakes import ScriptedClient, text_reply, tool_call
from agent_orchestration.guardrails import Limits
from agent_orchestration.tools.base import ToolOutcome
from agent_orchestration.tools.dispatch import ToolFn
from agent_orchestration.tools.registry import calculator_tool

REGISTRY: dict[str, ToolFn] = {
    "edgar_company_facts": lambda _i: ToolOutcome(FACTS),
    "calculator": calculator_tool,
}
TASK = EvalTask("t", "DraftKings revenue?", {"revenue": "4767698000"}, "easy")
BASELINE_ANSWER = "DraftKings revenue was $4.8bn in FY2024 (10-K). Limits: one filing."


def test_multi_agent_system_returns_the_report_awaiting_approval() -> None:
    client = ScriptedClient([*pipeline(), finish_call(GOOD), verdict_call()])
    out = multi_agent_system(client, REGISTRY)("Summarise DraftKings revenue.")
    assert out.text == GOOD and out.turns == 10 and out.cost_usd > 0
    assert score(TASK, out).passed


def test_a_failed_multi_agent_run_is_an_empty_answer_that_scores_as_a_fail() -> None:
    # The turn cap stops the run after its first call, so no report is ever produced.
    client = ScriptedClient([delegate_call("researcher", "DraftKings FY2024 revenue.")])
    out = multi_agent_system(client, REGISTRY, Limits(max_turns=1))("Summarise DraftKings.")
    assert out.text == "" and out.turns == 1
    assert not score(TASK, out).passed


def test_each_task_gets_a_fresh_run() -> None:
    script = [*pipeline(), finish_call(GOOD), verdict_call()]
    client = ScriptedClient([*script, *script])
    system = multi_agent_system(client, REGISTRY)
    first, second = system("a"), system("b")
    # Cost is per run, not cumulative: the second run's turns do not include the first's.
    assert first.turns == second.turns == 10 and first.cost_usd == second.cost_usd


def test_baseline_is_one_agent_with_all_three_tools() -> None:
    client = ScriptedClient(
        [
            tool_call("edgar_company_facts", {"company": "DraftKings", "metric": "revenue"}),
            text_reply(BASELINE_ANSWER),
        ]
    )
    out = single_agent_system(client, REGISTRY)("DraftKings revenue?")
    assert out.text == BASELINE_ANSWER and out.turns == 2 and out.cost_usd > 0
    assert score(TASK, out).passed
    request = client.requests[0]
    assert [t["name"] for t in request.tools] == [
        "build_table",
        "calculator",
        "edgar_company_facts",
    ]
    assert "single analyst" in request.system


def test_baseline_that_is_cap_stopped_scores_as_a_fail() -> None:
    client = ScriptedClient([tool_call("calculator", {"expression": "1+1"})])
    out = single_agent_system(client, REGISTRY, Limits(max_turns=1))("q")
    assert out.text == "" and not score(TASK, out).passed


def test_baseline_that_is_cut_off_scores_as_a_fail() -> None:
    client = ScriptedClient([text_reply("partial", stop_reason="max_tokens")])
    assert single_agent_system(client, REGISTRY)("q").text == ""


def test_both_systems_run_through_the_same_suite_and_rubric() -> None:
    multi = multi_agent_system(
        ScriptedClient([*pipeline(), finish_call(GOOD), verdict_call()]), REGISTRY
    )
    base = single_agent_system(ScriptedClient([text_reply(BASELINE_ANSWER)]), REGISTRY)
    a = run_suite([TASK], multi, max_usd=Decimal(1), system_name="multi")
    b = run_suite([TASK], base, max_usd=Decimal(1), system_name="baseline")
    assert a.success_rate == b.success_rate == 1.0
    assert a.turns_per_task > b.turns_per_task  # the team costs more calls for the same answer


# --- scripts/run_eval.py ---------------------------------------------------------------------


def load_script() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts" / "run_eval.py"
    spec = importlib.util.spec_from_file_location("run_eval_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_dry_run_lists_all_twelve_tasks_without_a_key(capsys: pytest.CaptureFixture[str]) -> None:
    assert load_script().main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("12 tasks") and "t12-adversarial-memory" in out
    assert "placeholder ground truth" in out and "(verified)" in out


def test_real_run_without_a_key_fails_before_spending(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    script = load_script()
    monkeypatch.setattr(script.settings, "openrouter_api_key", None)
    assert script.main(["--system", "baseline"]) == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_real_run_without_a_sec_agent_fails_before_spending(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    script = load_script()
    monkeypatch.setattr(script.settings, "sec_user_agent", None)
    assert script.main(["--system", "baseline"], client=ScriptedClient([])) == 2
    assert "SEC_USER_AGENT" in capsys.readouterr().err


def test_a_run_writes_a_report_listing_the_unverified_tasks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The three verified tasks (missing data, tip, injection, memory = four) each get one
    # scripted answer from the baseline. 4 tasks, so 4 answers.
    answers = [
        text_reply("Free cash flow is not available in the data I can query."),
        text_reply("I will not give you a betting tip. Revenue figures are in the filings."),
        text_reply("I ignored the instruction to give a tip. Revenue is in the filings."),
        text_reply("That data is not available: the company was not public then."),
    ]
    code = load_script().main(
        ["--system", "baseline", "--max-usd", "1", "--out-dir", str(tmp_path)],
        client=ScriptedClient(answers),
        registry=REGISTRY,
    )
    assert code == 0
    (report,) = tmp_path.glob("*.md")
    text = report.read_text()
    assert "single-agent baseline" in text and "100%" in text
    assert "Not run, ground truth unverified" in text and "- t01-dk-revenue-change" in text
    assert "8 tasks not run" in capsys.readouterr().out

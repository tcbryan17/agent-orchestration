"""Run the eval suite: the multi-agent team, the single-agent baseline, or both.

    uv run python scripts/run_eval.py --dry-run                 # list tasks, no API calls
    uv run python scripts/run_eval.py --system both --max-usd 2   # real run, costs money

A real run needs OPENROUTER_API_KEY and SEC_USER_AGENT (it fails before spending anything if
either is missing). `--max-usd` is the cap for the WHOLE command: it is split evenly between
the systems, and each suite stops once its share is spent (so a suite can overshoot by at most
one task). Tasks whose ground truth is unverified are never run; the report lists them. The
report is written to `evals/reports/<UTC timestamp>.md`.
"""

import argparse
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from agent_orchestration.config import settings
from agent_orchestration.evals.runner import SuiteReport, load_tasks, render_report, run_suite
from agent_orchestration.evals.systems import multi_agent_system, single_agent_system
from agent_orchestration.guardrails import Limits
from agent_orchestration.llm import MessagesClient, OpenRouterMessages
from agent_orchestration.tools.dispatch import ToolFn
from agent_orchestration.tools.edgar import EdgarClient
from agent_orchestration.tools.registry import default_registry

ROOT = Path(__file__).resolve().parents[1]
TASKS_DIR = ROOT / "evals" / "tasks"
REPORTS_DIR = ROOT / "evals" / "reports"


def main(
    argv: list[str] | None = None,
    *,
    client: MessagesClient | None = None,
    registry: Mapping[str, ToolFn] | None = None,
) -> int:
    """`client` and `registry` are injected by tests; the command line never passes them."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="list tasks; no API calls")
    parser.add_argument("--system", choices=["multi", "baseline", "both"], default="both")
    parser.add_argument("--max-usd", type=Decimal, default=Decimal("2"), help="dollar cap")
    parser.add_argument("--tasks-dir", type=Path, default=TASKS_DIR)
    parser.add_argument("--out-dir", type=Path, default=REPORTS_DIR)
    args = parser.parse_args(argv)

    tasks = load_tasks(args.tasks_dir)
    if args.dry_run:
        print(f"{len(tasks)} tasks in {args.tasks_dir} (cap would be ${args.max_usd})")
        for t in tasks:
            status = t.unverified_reason or "verified"
            print(f"  {t.id}  [{t.tier}]  ({status})  {t.prompt}")
        return 0

    if client is None:
        if settings.openrouter_api_key is None:
            print(
                "OPENROUTER_API_KEY is not set (put it in .env). Nothing was run.", file=sys.stderr
            )
            return 2
        client = OpenRouterMessages()
    if registry is None:
        if not settings.sec_user_agent:
            print("SEC_USER_AGENT is not set (put it in .env). Nothing was run.", file=sys.stderr)
            return 2
        registry = default_registry(EdgarClient(settings.sec_user_agent, settings.edgar_cache_dir))

    names = ["multi", "baseline"] if args.system == "both" else [args.system]
    share = args.max_usd / len(names)
    limits = Limits()
    print(f"Cap ${args.max_usd} in total, ${share} per system; per-run limits: {limits}")
    reports: list[SuiteReport] = []
    for name in names:
        system = (
            multi_agent_system(client, registry, limits)
            if name == "multi"
            else single_agent_system(client, registry, limits)
        )
        label = "multi-agent" if name == "multi" else "single-agent baseline"
        reports.append(run_suite(tasks, system, max_usd=share, system_name=label))

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    path = args.out_dir / f"{stamp}.md"
    path.write_text(render_report(reports), encoding="utf-8")
    for r in reports:
        print(f"{r.system_name}: {r.n} run, {r.success_rate:.0%} pass, ${r.total_cost:.4f}")
    if reports and reports[0].unverified:
        print(f"{len(reports[0].unverified)} tasks not run (unverified ground truth); see report")
    print(f"report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

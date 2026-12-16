"""Record one live run of a preset demo task, for the portfolio site's replay.

    uv run python scripts/record_run.py --task-id draftkings-revenue --max-usd 0.50

This makes REAL, PAID OpenRouter calls (a run is roughly 15 to 25 model calls on Haiku, a few
cents). It prints the dollar cap first and needs OPENROUTER_API_KEY and SEC_USER_AGENT.

What it writes, under `replay/`:
  runs/<run_id>.jsonl           every event, one JSON object per line (the full record)
  runs/<run_id>.manifest.json   the run manifest: git sha, models, prompt hashes, limits
  sample-run.json               the site's replay file, made by scripts/export_replay.py

Before writing anything it verifies the run's hash chain, so a recording that does not verify
is never published. The run ends "awaiting approval" unless you pass `--approve-as NAME`,
which records a person's approval (you, running this command) so the replay shows a finished
run. Never use a model name as the approver.
"""

import argparse
import json
import sys
import tomllib
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from agent_orchestration.audit import AuditChainSink, find_break
from agent_orchestration.config import settings
from agent_orchestration.events import EventType
from agent_orchestration.guardrails import Limits
from agent_orchestration.llm import MessagesClient, OpenRouterMessages
from agent_orchestration.orchestrator import resume_after_approval, run_task
from agent_orchestration.recorder import Recorder
from agent_orchestration.tools.dispatch import ToolFn
from agent_orchestration.tools.edgar import EdgarClient
from agent_orchestration.tools.registry import default_registry

sys.path.insert(0, str(Path(__file__).resolve().parent))  # so `export_replay` imports below
from export_replay import export  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def preset_task(path: Path, task_id: str) -> str:
    """The text of one preset task from demo_tasks.toml (the same file the API serves)."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for task in data.get("task", []):
        if task["id"] == task_id:
            return str(task["task"])
    known = ", ".join(t["id"] for t in data.get("task", []))
    raise SystemExit(f"unknown task id {task_id!r}; choose one of: {known}")


def record(
    *,
    task: str,
    client: MessagesClient,
    registry: Mapping[str, ToolFn],
    limits: Limits,
    out_dir: Path,
    sample_path: Path,
    approve_as: str | None = None,
) -> Path:
    """Run `task`, verify the audit chain, write the three files. Returns the JSONL path.

    Raises `RuntimeError` (and writes nothing) if the hash chain does not verify.
    """
    chain = AuditChainSink()
    recorder = Recorder(sinks=[chain])
    outcome = run_task(
        task=task, client=client, recorder=recorder, registry=registry, limits=limits
    )
    if approve_as and outcome.approval is not None:
        outcome = resume_after_approval(
            recorder=recorder,
            request=outcome.approval,
            approver=approve_as,
            approved=True,
            note="approved when the replay was recorded",
        )

    broken = find_break(chain.entries)
    if broken is not None:
        raise RuntimeError(f"audit chain does not verify (first bad entry: {broken}); not writing")

    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    jsonl = runs_dir / f"{recorder.run_id}.jsonl"
    jsonl.write_text("".join(e.model_dump_json() + "\n" for e in recorder.events), encoding="utf-8")
    started = next(e for e in recorder.events if e.type is EventType.RUN_STARTED)
    manifest: dict[str, Any] = started.payload.get("manifest", {})
    (runs_dir / f"{recorder.run_id}.manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    export(jsonl, sample_path)
    print(
        f"run {recorder.run_id}: {outcome.status}, {outcome.turns} model calls, "
        f"${outcome.cost_usd:.4f}, chain verified over {len(chain.entries)} events"
    )
    return jsonl


def main(
    argv: list[str] | None = None,
    *,
    client: MessagesClient | None = None,
    registry: Mapping[str, ToolFn] | None = None,
) -> int:
    """`client` and `registry` are injected by tests; the command line never passes them."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-id", default="draftkings-revenue", help="a preset task id")
    parser.add_argument("--max-usd", type=Decimal, default=Decimal("0.50"), help="dollar cap")
    parser.add_argument("--approve-as", help="record this person's approval after the run")
    parser.add_argument("--tasks-file", type=Path, default=settings.demo_tasks_path)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "replay")
    parser.add_argument("--sample", type=Path, default=ROOT / "replay" / "sample-run.json")
    args = parser.parse_args(argv)

    task = preset_task(args.tasks_file, args.task_id)
    limits = Limits(max_usd=args.max_usd)
    print(
        f"This makes real, paid API calls. Dollar cap for the run: ${limits.max_usd} "
        f"(turn cap {limits.max_turns})."
    )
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
    try:
        jsonl = record(
            task=task,
            client=client,
            registry=registry,
            limits=limits,
            out_dir=args.out_dir,
            sample_path=args.sample,
            approve_as=args.approve_as,
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"events: {jsonl}\nreplay: {args.sample}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

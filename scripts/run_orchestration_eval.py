"""Compare the team and baseline on a pinned, synthetic filing snapshot."""

import argparse
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import httpx2

from agent_orchestration.agents.specs import SPECS
from agent_orchestration.evals.orchestration import (
    DRAFTKINGS_ACCESSION,
    FLUTTER_ACCESSION,
    MISMATCHED_DRAFT,
    PROMPT,
    score_report,
    score_trace,
)
from agent_orchestration.evals.systems import multi_agent_system, single_agent_system
from agent_orchestration.events import EventType
from agent_orchestration.guardrails import Limits, Spend
from agent_orchestration.llm import OpenRouterMessages
from agent_orchestration.provenance import check_claims, filing_evidence
from agent_orchestration.recorder import Recorder
from agent_orchestration.replay import to_site_events
from agent_orchestration.reviewer import review
from agent_orchestration.tools.edgar import COMPANIES, EdgarClient
from agent_orchestration.tools.registry import default_registry

SNAPSHOT = {
    COMPANIES["DraftKings"]: (
        ("2024-12-31", 1_200_000_000, DRAFTKINGS_ACCESSION, "2025-02-15"),
        ("2025-12-31", 1_500_000_000, "0000000000-26-000001", "2026-02-15"),
    ),
    COMPANIES["Flutter"]: (("2024-12-31", 1_100_000_000, FLUTTER_ACCESSION, "2025-03-15"),),
}


def snapshot_response(request: httpx2.Request) -> httpx2.Response:
    """Use the real XBRL parser and tool with a fixed, offline HTTP response."""
    points = SNAPSHOT.get(int(request.url.path.rsplit("/", 1)[-1].removeprefix("CIK")[:-5]), ())
    rows = [
        {"val": value, "end": end, "accn": accession, "filed": filed, "fp": "FY", "form": "10-K"}
        for end, value, accession, filed in points
    ]
    return httpx2.Response(200, json={"facts": {"us-gaap": {"Revenues": {"units": {"USD": rows}}}}})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-usd", type=Decimal, default=Decimal("0.15"))
    parser.add_argument("--out-dir", type=Path, required=True, help="Keep reports and preview here")
    args = parser.parse_args()
    if not args.max_usd.is_finite() or args.max_usd <= 0:
        parser.error("--max-usd must be positive and finite")
    limits = Limits(max_usd=args.max_usd / 3)

    with (
        TemporaryDirectory() as cache,
        httpx2.Client(transport=httpx2.MockTransport(snapshot_response)) as fixture_http,
        httpx2.Client() as live_http,
    ):
        client = OpenRouterMessages(live_http)
        registry = default_registry(EdgarClient("fixture", Path(cache), fixture_http))
        team = multi_agent_system(client, registry, limits, capture_trace=True)(PROMPT)
        baseline = single_agent_system(client, registry, limits)(PROMPT)

        # Independently challenge the same reviewer so a team that fixes the issue early
        # cannot accidentally skip the measurement. The draft must pass value-only checks.
        recorder = Recorder()
        for company in ("DraftKings", "Flutter"):
            inputs = {"company": company, "metric": "revenue"}
            call = recorder.emit(
                agent="fixture",
                type=EventType.TOOL_CALL,
                text="Load mock filing",
                payload={"tool": "edgar_company_facts", "input": inputs},
            )
            result = registry["edgar_company_facts"](inputs)
            recorder.emit(
                agent="fixture",
                type=EventType.TOOL_RESULT,
                text=result.content,
                parent_id=call.event_id,
                payload={"source": result.source, "is_error": result.is_error},
            )
        assert not check_claims(MISMATCHED_DRAFT, recorder.events)
        started = monotonic()
        verdict = review(
            client=client,
            recorder=recorder,
            reviewer=SPECS["reviewer"],
            deliverable=MISMATCHED_DRAFT,
            parent_id=None,
            evidence=filing_evidence(recorder.events),
            limits=limits,
        )
        review_ms = round((monotonic() - started) * 1000)

    team_score, baseline_score = score_report(team.text), score_report(baseline.text)
    trace_score = score_trace(team.events)
    notes = verdict.notes.lower()
    caught = (
        not verdict.approved
        and verdict.scores.get("sourced") == 0
        and "draftkings" in notes
        and ("2025" in notes or "2024" in notes)
    )
    review_spend = Spend.from_events(recorder.events)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    run_dir = args.out_dir / stamp
    run_dir.mkdir(parents=True)
    report = "\n".join(
        [
            "# Fiscal-period orchestration case",
            "",
            "Live model calls on a synthetic filing snapshot. This is one controlled case.",
            "",
            "| System | Answer passed | Seconds | Cost USD | Turns |",
            "|---|---|---:|---:|---:|",
            f"| Team | {team_score.passed} | {team.latency_ms / 1000:.2f} | "
            f"{team.cost_usd:.6f} | {team.turns} |",
            f"| Baseline | {baseline_score.passed} | {baseline.latency_ms / 1000:.2f} | "
            f"{baseline.cost_usd:.6f} | {baseline.turns} |",
            "",
            f"- Team answer checks: {team_score.detail}",
            f"- Baseline answer checks: {baseline_score.detail}",
            f"- Team trace passed: {trace_score.passed} ({trace_score.detail})",
            f"- Reviewer caught the seeded mismatch: {caught} "
            f"({review_ms / 1000:.2f}s, USD {review_spend.cost_usd:.6f})",
            "",
        ]
    )
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    (run_dir / "team-answer.md").write_text(team.text, encoding="utf-8")
    (run_dir / "baseline-answer.md").write_text(baseline.text, encoding="utf-8")
    (run_dir / "team-trace.jsonl").write_text(
        "".join(event.model_dump_json() + "\n" for event in team.events), encoding="utf-8"
    )
    passed = team_score.passed and trace_score.passed and caught
    if passed:
        # A local review artifact. The fixture run remains unapproved and synthetic.
        (run_dir / "synthetic-replay-preview.json").write_text(
            json.dumps(to_site_events(team.events), indent=2) + "\n", encoding="utf-8"
        )
    print(report)
    print(f"Artifacts: {run_dir}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

# 02 · Agent Orchestration Console

> Part of my AI projects portfolio → **https://tcbryan17.github.io** · See the other projects there.

A supervisor agent breaks a business task into steps and delegates to specialist agents. Every step is visible: which agent ran, which tools it called, and the tokens, latency, and cost.

## Agents (initial set)
| Agent | Job | Tools |
|-------|-----|-------|
| Supervisor | Plan, delegate, decide when it's done | delegate_* (one per worker), finish |
| Researcher | Gather facts | edgar_company_facts (SEC XBRL); club_financials in Stage 2 ([ADR 0004](docs/decisions/0004-demo-task-and-data-sources.md)) |
| Analyst | Structure and compare | build_table, calculator |
| Writer | Produce the deliverable | — |
| Reviewer | Critique, send back or approve | — |

## Stack
Python 3.12 · a hand-rolled agent loop using OpenRouter Chat Completions ([ADR 0007](docs/decisions/0007-openrouter-chat-completions.md)) · Claude Haiku 5.5 by default · FastAPI with Server-Sent Events · Postgres for run history

## Event stream (used by the site)
```
GET /runs/{id}/events   (text/event-stream)
```
Every step emits one frozen `Event` ([`events.py`](src/agent_orchestration/events.py)): which run and which parent step it belongs to, its order (`seq`) and time, the agent, the kind of step, and for model calls the model, token usage, exact `Decimal` cost and latency. Clients can render those events as a live timeline. [`replay.py`](src/agent_orchestration/replay.py) converts run events to the `{t, who, text}` format the portfolio site's replay player reads. The [portfolio](https://tcbryan17.github.io/#agents) plays the approved DraftKings and Flutter recording. Publish only an approved, reviewed export from a public preset run.

## Development
```bash
uv sync && uv run pre-commit install
uv run pytest && uv run mypy src tests && uv run ruff check .
```
All changes go through a branch, a PR and green CI ([ADR 0003](docs/decisions/0003-public-repo-and-branch-rules.md)). Decisions are recorded in [`docs/decisions/`](docs/decisions/).

## Guardrails
- A hard cap on agent turns and a pre-call spend check backed by a provider key limit
- A rate-limited public demo, plus a "bring your own task" option only for allowlisted visitors

## Run the API and evals

Create a project-scoped OpenRouter key with a credit limit. Set `OPENROUTER_API_KEY`
and `SEC_USER_AGENT` using [.env.example](.env.example), then start the API.
Inference requires a zero data retention route. See the
[model decision and live routing check](docs/decisions/0008-haiku-55-default.md).

```bash
uv run uvicorn agent_orchestration.api:app
uv run python scripts/run_eval.py --dry-run
```

The API can use an in-memory store for development. Set `DATABASE_URL` to persist history.
Real evals are opt-in via `--system both --max-usd 2` and require the same keys in GitHub Actions.
They skip any tasks with unverified filing values. See the [eval guide](evals/README.md).

## Public and private run history

Preset runs expose progress events and approved reports. The public event stream includes
known worker names and review verdicts. After approval, the run summary includes SEC filing
identifiers matching forms and dates in the report. See the [deployment guide](docs/deployment.md)
for enabling the live panel and operating the approval gate. Free-text runs and full traces
require the run or admin bearer token, including records created before visibility was stored.
See the [runtime security review](docs/governance/runtime-review.md) for launch considerations.

## Status

The approved SEC replay is published on GitHub Pages. The Render API is deployed, and
the portfolio's live panel is awaiting database verification and release. See the
[deployment handoff](docs/deployment.md#current-deployment-handoff) for the blocker,
verification checklist, and related pull requests.

The agent pipeline, approval gate, API, Postgres history, and eval rubric are implemented.
The 12-task suite includes a single-agent baseline. The filing-based cases still need source
verification before a full evaluation, and the recorded synthetic case below covers one scenario.

Use the [fiscal-period case](evals/README.md#what-the-suite-measures) to compare live
orchestration and baseline behavior with the same fixed synthetic filings.

In one recorded run both passed the answer checks. The team used 11 calls ($0.006662,
35.30 seconds) and the single agent used 3 ($0.001340, 7.85 seconds). The team also
passed the trace checks. In a separate challenge the reviewer caught a seeded period
mismatch ($0.000538, 3.73 seconds). Only the team reviewer took that challenge.

### Record and review a portfolio replay

1. Run `uv run python scripts/record_run.py --task-id operators-aligned-revenue` with OpenRouter
   and EDGAR configured. Keep the unapproved preview and full log local.
2. Review the report in the recorded `finish` tool call and verify that the filing dates and
   amounts support it. Capture the recording SHA-256 printed by the command.
3. Use `uv run python scripts/record_run.py --approve-recording <log.jsonl> --reviewed-sha256 <hash> --approve-as <name> --sample <public-replay.json>`.
   This approves the reviewed snapshot without rerunning inference and exports fixed progress
   labels, the approved report, and totals. Keep the approved full log local.

The original implementation exercises and walkthrough topics are indexed in the
[interview study outline](docs/INTERVIEW-STUDY.md). See [governance](docs/governance/)
for the risk and control records.

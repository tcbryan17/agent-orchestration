# 02 · Agent Orchestration Console

> Part of my AI projects portfolio → **https://tcbryan17.github.io** · See the other projects there.

A supervisor agent breaks a business task into steps and delegates to specialist agents. Every step is visible: which agent ran, which tools it called, and the tokens, latency, and cost.

## Agents
| Agent | Job | Tools |
|-------|-----|-------|
| Supervisor | Plan, delegate to the three workers, and call `finish` with the final report | `delegate_researcher`, `delegate_analyst`, `delegate_writer`, `finish` |
| Researcher | Gather facts from SEC filings | `edgar_company_facts` (SEC XBRL numbers only; `club_financials` is planned for Stage 2, [ADR 0004](docs/decisions/0004-demo-task-and-data-sources.md)) |
| Analyst | Structure and compare | `calculator`, `build_table` |
| Writer | Produce the briefing | none |
| Reviewer | Independent check, run as the gate inside `finish` (not a delegate); can send the report back | none (answers through `submit_verdict`) |

A report only leaves the system after it passes the release gate in `finish`: a content policy check, a provenance check (every figure must match a tool result), then the reviewer. After that a person must approve it. Nothing is marked finished without that approval.

## Stack
Python 3.12 · a hand-rolled agent loop on the `anthropic` SDK ([ADR 0001](docs/decisions/0001-hand-rolled-agent-loop.md)) · Claude Haiku 5.5 by default, upgraded per agent only on eval evidence ([ADR 0002](docs/decisions/0002-haiku-first-models.md)) · FastAPI with Server-Sent Events · Postgres for run history ([ADR 0005](docs/decisions/0005-run-history-storage.md)) · hosting proposed: Fly.io + Neon ([ADR 0006](docs/decisions/0006-public-demo-hosting.md))

## API
| Endpoint | What it does |
|---|---|
| `GET /health` | liveness check |
| `GET /tasks` | the preset demo tasks (`demo_tasks.toml`) |
| `POST /runs` | start a run: `{"task_id": "..."}` for a preset, or `{"task": "..."}` with `Authorization: Bearer <RUN_API_TOKEN>` (allowlisted visitors only). Returns 202 with a `run_id` |
| `GET /runs/{id}` | status, spend, workers run, pending approval, final report |
| `GET /runs/{id}/events` | live event stream (`text/event-stream`); reconnect with `Last-Event-ID` |
| `POST /runs/{id}/approvals/{request_id}` | approve or deny, with `Authorization: Bearer <ADMIN_TOKEN>` |

Every run response carries an AI notice: figures come from SEC XBRL filings, may contain errors, and are not financial or betting advice.

## Event stream (used by the site)
Every step emits one frozen `Event` ([`events.py`](src/agent_orchestration/events.py)): which run and which parent step it belongs to, its order (`seq`) and time, the agent, the kind of step, and for model calls the model, token usage, exact `Decimal` cost and latency. The UI renders events as a live timeline. Each run's events form a hash chain ([`audit.py`](src/agent_orchestration/audit.py)) so tampering is detectable. One run is recorded to `replay/` by `scripts/record_run.py`, and [`replay.py`](src/agent_orchestration/replay.py) converts it to the `{t, who, text}` format the portfolio site's replay player reads.

## How to run
```bash
uv sync && uv run pre-commit install
cp .env.example .env                       # then add ANTHROPIC_API_KEY and SEC_USER_AGENT
docker compose up -d --wait                # local Postgres on port 5435 (optional)
uv run python -m agent_orchestration.db.migrate   # only if DATABASE_URL is set
uv run uvicorn agent_orchestration.api:app --reload
uv run python scripts/run_eval.py --dry-run       # list the 12 eval tasks, no API calls
uv run python scripts/record_run.py --help        # record a live run for the site (costs cents)
```
Without `DATABASE_URL` the API keeps runs in memory (they vanish on restart). Without `ANTHROPIC_API_KEY` it starts, but `POST /runs` answers 503.

## Development
```bash
uv run pytest && uv run mypy src tests && uv run ruff check .
```
All changes go through a branch, a PR and green CI ([ADR 0003](docs/decisions/0003-public-repo-and-branch-rules.md)). Decisions are recorded in [`docs/decisions/`](docs/decisions/). Deployment steps: [`docs/deployment.md`](docs/deployment.md).

## Design choices
Each choice has a guide with the options considered, the one chosen and the interview questions ([`docs/concepts/`](docs/concepts/)).

| Choice | What was picked | Guide |
|---|---|---|
| Agent loop | hand-rolled, every `stop_reason` handled on purpose; `max_tokens` fails loudly | [C1](docs/concepts/c01-agent-loop.md) |
| Tool dispatch | explicit registry, per-agent allowlist checked first, errors returned not raised | [C2](docs/concepts/c02-tool-dispatch.md) |
| Tool schemas | strict schemas with enums, so a small model cannot invent a company or metric | [C3](docs/concepts/c03-tool-schema.md) |
| Untrusted output | tools return numbers only, and results are wrapped and marked as data | [C4](docs/concepts/c04-untrusted-tool-output.md) |
| Handoff | a brief plus earlier results passed by value; workers never see the supervisor's history | [C5](docs/concepts/c05-supervisor-handoff.md) |
| Run state | derived from the event log, so state cannot disagree with the audit trail | [C6](docs/concepts/c06-run-state.md) |
| Budget | one cap per run, checked before each call against the worst case | [C7](docs/concepts/c07-budget-guardrails.md) |
| Reviewer | a gate on `finish` with a structured verdict; at the revision cap it escalates to a person | [C8](docs/concepts/c08-reviewer-loop.md) |
| Human approval | a person signs off before anything is published; the decision binds to the exact text | [C9](docs/concepts/c09-human-approval.md) |
| Content policy | deterministic patterns: tips block, ambiguous inducements flag | [C10](docs/concepts/c10-content-policy.md) |
| Audit and provenance | a hash chain per run; every figure must match a tool result at its written precision | [C11](docs/concepts/c11-audit-provenance.md) |
| Evals | numbers plus a policy gate, same rubric for the team and a single-agent baseline | [C12](docs/concepts/c12-eval-rubric.md) |

## Guardrails
- A hard cap on model calls and dollars per run, shared by every agent in the run (defaults 30 calls and $0.50, `TODO(human) LIMITS`)
- A cap on reviewer revisions, after which the report goes to a person
- A rate-limited public demo (per IP, plus a daily dollar cap across all runs), and a "bring your own task" option only for allowlisted visitors
- A request body cap, security headers, a CORS allowlist, docs off by default, and task text never logged

## Status
Built and tested with a scripted fake model (no API key needed in CI): the agent loop, tools, supervisor and workers, release gate, approval, audit chain, the API with SSE and Postgres, and the eval harness with 12 tasks and a single-agent baseline.

Still to do, and mostly the owner's:
- Run it live once and record the replay (`scripts/record_run.py`), then update the portfolio site.
- Verify the eval ground truth against SEC filings (the runner skips unverified tasks), then run the evals.
- Decide hosting ([ADR 0006](docs/decisions/0006-public-demo-hosting.md), Proposed) and deploy ([docs/deployment.md](docs/deployment.md)).
- Review the policy rules, limits and other defaults marked `TODO(human)` (the full list is in [docs/concepts/README.md](docs/concepts/README.md)).

The demo task is a **football finance analyst** comparing Premier League clubs and sports-betting operators from their public filings ([ADR 0004](docs/decisions/0004-demo-task-and-data-sources.md)). Plan: [docs/PLAN.md](docs/PLAN.md). Governance: [docs/governance/](docs/governance/).

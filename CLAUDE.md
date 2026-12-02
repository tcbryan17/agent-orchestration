# CLAUDE.md

Guidance for Claude Code, and context for anyone (human or AI) working in this repo.

## What this is
A supervisor agent breaks a business task into steps and delegates to specialist agents (researcher, analyst, writer, reviewer). Every step is traced: which agent ran, which tools it called, tokens, latency and cost. The portfolio site (`../portfolio-site`) replays one recorded run. See `README.md` and `docs/PLAN.md`.

**This is a learning-first portfolio project.** The owner must be able to explain every important piece in an interview or to a customer. Building it is only half the goal.

## How we work together
- **The owner types the core concepts.** That means the agent loop and `stop_reason` handling, tool schemas and dispatch, supervisor handoff and the context boundary, the reviewer loop and how it terminates, turn and dollar guardrails, cost from `usage`, the event schema, and the eval rubric. For these, Claude sets up the surrounding code, leaves a single `TODO(human)`, explains the trade-offs, and waits. Claude does not write them.
  - **Exception, 2026-12-02:** the owner asked Claude to build all the remaining phases and to leave only the items they would likely change. So Claude implemented C1 to C12 with the best-practice option and left `TODO(human)` markers where the owner's judgement matters. The interview answers in each concept guide are still the owner's. Any concept change after that goes back to the default rule above.
- **Claude writes boilerplate**: project config, CI, FastAPI/SSE plumbing, DB models, Docker, fakes for tests, export scripts.
- **Small choices: just decide** and mention the choice in one line. **Architectural choices: ask** with options and a recommendation, then record the decision in `docs/decisions/` (never edit an accepted record; supersede it).
- Explain *why* something works, not just *what* it does.
- **Subagents (owner's standing preference):** use them where appropriate, such as parallel research, broad searches and independent lookups. Pick the model by difficulty: **Sonnet** for moderately complex work, **Haiku** for simple lookups. Core concepts the owner types are never delegated. Since 2026-11-26: **Sonnet** subagents write all implementation code, **Opus** only reviews written code against the tests and plan, and **Fable** is reserved for very important, wide-ranging problems.

## Branching and CI/CD
- Never commit to `main`. Work on `<type>/<slug>` branches (`feat/`, `fix/`, `chore/`, `docs/`), open a PR, let CI pass, squash-merge. A GitHub ruleset enforces this (ADR 0003); a pre-commit hook catches local mistakes.
- The owner merges PRs. Claude opens them.
- CI must never need an API key: tests use a fake client. Live tests are marked `live` and run only with `-m live`.
- **Never check out a PR from an outside contributor locally.** Its `pyproject.toml`, `uv.lock`, pre-commit config, `.claude/settings.json` and `CLAUDE.md` would run or load on the owner's machine. Review outside PRs on GitHub only.
- Commits use the owner's GitHub no-reply address (set in this repo's local git config), never a personal email.

## Secrets
- **Claude must never read, print, edit or source `.env` files** (`.env`, `.env.local`, `.env.*`) anywhere in this repo. This is enforced, not just requested: `permissions.deny` rules in `.claude/settings.json`, plus the owner's user-level Bash hook (`~/.claude/hooks/block-env-bash.sh`). `.env.example` is allowed and must stay up to date when config is added.
- When a config value is needed, ask the owner or read it through `settings` in code. Secrets are `SecretStr`.

## Commands
```bash
cp .env.example .env            # first time only, then the owner fills in the key
uv sync                         # install deps into .venv
uv run pre-commit install       # one-time: lint/format/mypy + no-commit-to-main before each commit
uv run pytest                   # tests (live tests skipped)
uv run pytest -m live           # real API calls; costs money, owner runs explicitly
docker compose up -d --wait     # local Postgres 18 on localhost:5435 (needs Docker running)
uv run python -m agent_orchestration.db.migrate   # apply migrations to DATABASE_URL
uv run uvicorn agent_orchestration.api:app --reload   # the API (in-memory store without DATABASE_URL)
uv run python scripts/run_eval.py --dry-run     # list the 12 eval tasks; a real run costs money
uv run python scripts/record_run.py --help      # record a live run for the site (costs cents)
uv run python scripts/purge_runs.py --dry-run   # retention: list runs older than RETENTION_DAYS
uv run mypy src tests           # type check (strict)
uv run ruff check .             # lint
uv run ruff format .            # format
```
Before calling work done, run pytest, mypy and ruff check.

Under Claude Code's Bash sandbox, `uv` can't write its usual cache, so prefix commands (including `git commit`, whose hooks call `uv run`) with `UV_CACHE_DIR="$TMPDIR/uvcache"`.

## Conventions
- Python 3.12, managed by `uv`, src layout: `src/agent_orchestration/`.
- Model calls use the official `anthropic` SDK directly with a hand-rolled loop (ADR 0001). No agent frameworks.
- Every agent defaults to `claude-haiku-5-5` (ADR 0002). Models are set per agent; upgrades need eval evidence and an ADR.
- The event schema is a contract with the portfolio site's replay. Change both together.

## Current status (updated 2026-12-02)
**Built (Phases 0 to 8, on stacked branches awaiting PRs):** the event schema and cost tracking; the agent loop (C1) and budget check (C7); tools, dispatch, strict schemas and the untrusted-output wrapper (C2 to C4); the supervisor handoff, run state and audit chain (C5, C6, C11); the reviewer, approval gate, content policy, provenance check and orchestrator (C8 to C11); the FastAPI app with SSE and Postgres run history (ADR 0005); the eval rubric, both eval systems, 12 tasks and the eval CLI (C12); and the deploy files, `scripts/record_run.py` and the governance updates. All 12 concepts were **implemented by Claude at the owner's request on 2026-12-02**, with a "What was chosen" section in each guide in `docs/concepts/`. Tests use `ScriptedClient`, so CI never needs a key.

**Not done, and the owner's:** every `TODO(human)` marker (the full list with file locations is in `docs/concepts/README.md`, section "Left for the owner"); verifying the eval ground truth against SEC filings (the runner skips unverified tasks); the first live run and `scripts/record_run.py`, then updating the portfolio site; accepting or replacing ADR 0006 (hosting, Proposed) and the deployment itself (`docs/deployment.md`); the Why review of ADR 0005 (written by Claude); and the interview answers in each concept guide. The Dockerfile has not been built yet.

**Branches** (stacked, each built on the one before): `feat/agent-loop` (C1, C7), `feat/tools` (C2 to C4), `feat/supervisor` (C5, C6, C11 audit), `feat/review-guardrails` (C8 to C11 provenance, orchestrator), `feat/api-sse` (Phase 6), `feat/evals` (Phase 7), `feat/deploy-replay` (Phase 8). The owner merges the PRs in that order.

**Decisions:** ADRs 0001 to 0005 are accepted. ADR 0006 (hosting: Fly.io + Neon recommended) is Proposed.

**Owner to-dos (carried over):**
- Add `ANTHROPIC_API_KEY` (with a spend limit), `COMPANIES_HOUSE_API_KEY` and `SEC_USER_AGENT` (a project alias) to `.env`.
- GitHub account hygiene: "Keep my email addresses private", "Block command line pushes that expose my email", `gh auth status` scopes, 2FA, PATs, OAuth apps, SSH keys, webhooks; decide whether to remove the personal email from older commits.
- Fill the "to verify" items in `docs/governance/` against the source texts, and rate the risk register.

**Governance thread:** see `docs/PLAN.md` (NIST AI RMF, ISO 42001). Controls are marked "implemented" in `docs/governance/controls-map.md` only where code and tests exist; deployment controls stay planned.

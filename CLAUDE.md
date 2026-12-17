# CLAUDE.md

Guidance for Claude Code, and context for anyone (human or AI) working in this repo.

## What this is
A supervisor agent breaks a business task into steps and delegates to specialist agents (researcher, analyst, writer, reviewer). Each run traces agent and tool activity, tokens, latency and cost. The portfolio site has an illustrative Agents replay. Connecting a recorded run is part of Phase 8. See `README.md` and `docs/PLAN.md`.

**This is a learning-first portfolio project.** The owner must be able to explain every important piece in an interview or to a customer. Building it is only half the goal.

## How we work together
- The assistant can implement the core concepts and resolve implementation decisions. Record the decisions, alternatives and relevant code paths for later interview study in [docs/INTERVIEW-STUDY.md](docs/INTERVIEW-STUDY.md).
- Use the existing acceptance tests and concept guides to verify each change. Record architectural changes in a new ADR when they supersede an accepted decision.
- Interactive notes and a line-by-line walkthrough are a separate future task.
- Follow [AGENTS.md](AGENTS.md) for subagent selection and portfolio repository access.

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
uv run mypy src tests           # type check (strict)
uv run ruff check .             # lint
uv run ruff format .            # format
```
Before calling work done, run pytest, mypy and ruff check.

Under Claude Code's Bash sandbox, `uv` can't write its usual cache, so prefix commands (including `git commit`, whose hooks call `uv run`) with `UV_CACHE_DIR="$TMPDIR/uvcache"`.

## Conventions
- Python 3.12, managed by `uv`, src layout: `src/agent_orchestration/`.
- Model calls use OpenRouter Chat Completions through the hand-rolled loop and local `MessagesClient` contract (ADR 0007).
- Every agent defaults to `anthropic/claude-haiku-5.5` (ADR 0008). Models are set per agent. A model change needs a matching budget rate card and evaluation evidence.
- The event schema is a contract with the portfolio site's replay. Change both together.

## Current status

C1–C12 are implemented and covered by the concept tests. See [the concept index](docs/concepts/)
and [the interview study outline](docs/INTERVIEW-STUDY.md). The API, SSE, Postgres storage and
retention follow ADR 0005. Eval cases with unverified filing figures remain disabled.

Live API runs use `OPENROUTER_API_KEY` with a provider credit limit and `SEC_USER_AGENT`
for the EDGAR tool. CI uses the scripted client and a mock HTTP transport.

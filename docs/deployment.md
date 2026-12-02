# Deployment runbook

Nothing is deployed yet. This page is the order of work for the owner, and a template: hosting
is a **Proposed** decision ([ADR 0006](decisions/0006-public-demo-hosting.md), marker
`TODO(human) HOSTING`). It assumes the recommendation, Fly.io for the API and Neon for
Postgres, the same pattern as `multimodal-doc-rag`. If you pick something else, the Dockerfile
and the database steps still apply.

## What exists

| Piece | File | Notes |
|---|---|---|
| Container image: multi-stage, pinned base, non-root user (uid 10001), health check on `/health`, one uvicorn worker | `Dockerfile`, `.dockerignore` | Written, **not yet built or run**. Build it once locally before trusting it. |
| Fly config: one always-on machine, request concurrency, health check, proxy and CORS settings | `fly.toml` | A template until ADR 0006 is accepted. |
| Local Postgres 18 on port 5435 | `docker-compose.yml` | Development only. |
| Migrations and the runner | `migrations/`, `src/agent_orchestration/db/migrate.py` | Run from your machine, with the owner role. |
| Run history, retention job | `store.py`, `scripts/purge_runs.py` | The app role cannot delete (ADR 0005). |
| Recording a replay | `scripts/record_run.py` | Live, paid; run locally. |
| API hardening: body cap, security headers, docs off, CORS allowlist, rate limits, daily spend cap | `api.py`, `ratelimit.py` | Built and tested (`tests/test_api.py`). |

### Docker in five lines
- An **image** is a frozen filesystem plus a start command; a **container** is a running copy.
- The `Dockerfile` has two stages: a *builder* installs dependencies with `uv`, and the final stage copies only the finished virtualenv, the prompts and `demo_tasks.toml`.
- `.dockerignore` keeps `.env*`, `tests/`, `evals/`, `replay/` and `.venv/` out of the build.
- Config and secrets are passed as **environment variables at run time**, never baked in.
- The container runs as user `app` (uid 10001), not root.

Try it locally (needs Docker running and `docker compose up -d --wait` for the database):

```bash
docker build -t agent-orchestration:test .
# Inside a container "localhost" is the container itself; reach the compose database via the
# host. host.docker.internal works on OrbStack and Docker Desktop.
docker run --rm -p 8000:8000 \
  -e DATABASE_URL=postgresql://agents:agents-dev-only@host.docker.internal:5435/agents \
  agent-orchestration:test
curl localhost:8000/health        # {"status":"ok"}
```
Without `ANTHROPIC_API_KEY` the API starts and `/health` works, but `POST /runs` answers 503.

## Steps, in order (owner)

1. **Decide hosting** (ADR 0006). Change its status to Accepted, or write a superseding record.
2. **Create a production Anthropic key** in the Anthropic Console, used only by the live API, with its own monthly **spend limit** set there (for example $10). The in-app daily cap (`DAILY_SPEND_CAP_USD`) is per process and resets on restart; this limit is the hard ceiling on what an abuser can spend. Keep it separate from the key in your `.env` that you use for evals and recording.
3. **Create the accounts and the database.** A Fly app and a Neon project. Check that Neon offers Postgres 17 or 18 (the migrations use plain SQL and need nothing special) and that you can reach it from your machine.
4. **Create the roles and apply the migration.** Use Neon's owner connection string (call it `$ADMIN_URL`), from your machine, never from the app:

   ```bash
   # Roles: one for the API, one for the retention job. Generate the passwords, copy them
   # straight into the secret stores below, and do not commit them.
   psql "$ADMIN_URL" <<SQL
   CREATE ROLE app_role LOGIN PASSWORD '<generated>';
   CREATE ROLE retention_role LOGIN PASSWORD '<generated>';
   SQL

   # The migration creates the `events` table (migrations/0001_events.sql).
   DATABASE_URL="$ADMIN_URL" uv run python -m agent_orchestration.db.migrate

   # The grants. With no UPDATE or DELETE for the app role, the database itself keeps the
   # run history append-only.
   psql "$ADMIN_URL" <<SQL
   GRANT USAGE ON SCHEMA public TO app_role, retention_role;
   GRANT SELECT, INSERT ON events TO app_role;
   GRANT SELECT, DELETE ON events TO retention_role;
   SQL
   ```
   `DATABASE_URL` for the API is the `app_role` URL; `RETENTION_DATABASE_URL` for the purge job is the `retention_role` URL. Neon may need `?sslmode=require` on the URLs.
5. **Set the secrets** on the Fly app (names match `.env.example`):

   ```bash
   flyctl secrets set --app <app> \
     ANTHROPIC_API_KEY=... SEC_USER_AGENT="AgentOrchestration <project-alias-email>" \
     DATABASE_URL=... ADMIN_TOKEN="$(openssl rand -hex 32)" RUN_API_TOKEN="$(openssl rand -hex 32)"
   ```
   `ADMIN_TOKEN` approves runs, so only you hold it. `RUN_API_TOKEN` lets allowlisted visitors send free-text tasks; leave it unset to disable free text. `fly.toml` already sets `TRUSTED_PROXY_HOPS=1`, `CORS_ORIGINS` and `API_DOCS=false`.
6. **Deploy:** `flyctl deploy --app <app>`, then confirm exactly one machine: `flyctl scale count 1`.
7. **Smoke test** (below).
8. **Schedule the retention job.** Run `scripts/purge_runs.py` daily with `RETENTION_DATABASE_URL` set (a scheduled GitHub Action or a Fly scheduled machine; `TODO(human) RETENTION` sets the days). Try `--dry-run` first.
9. **Record the replay** (below) and update the portfolio site.

## Smoke test
Replace `$API` with the app URL.

```bash
curl "$API/health"                                   # {"status":"ok"}
curl "$API/tasks"                                    # the three preset tasks
curl -i -X POST "$API/runs" -H 'content-type: application/json' \
  -d '{"task_id":"draftkings-revenue"}'              # 202 with a run_id (a few cents)
curl -N "$API/runs/<run_id>/events"                  # SSE; ends when it awaits approval
curl "$API/docs"                                     # must be 404
```
- **Approval:** `curl -X POST "$API/runs/<run_id>/approvals/<request_id>" -H "Authorization: Bearer $ADMIN_TOKEN" -H 'content-type: application/json' -d '{"approved":true,"note":"ok"}'`. Without the token it must answer 401.
- **Per-visitor rate limit** (the `TRUSTED_PROXY_HOPS` check): from one network, start more than `RATE_LIMIT_RUNS_PER_HOUR` runs and confirm the next one gets 429 with `Retry-After`; then confirm a request from another network (your phone on mobile data) still gets through. If everyone is limited together, the hop count is wrong. If nobody is ever limited, `X-Forwarded-For` is trusted too far.
- **One machine:** `flyctl status` shows a single machine.

## Recording the replay for the site
`scripts/record_run.py` runs one preset task live, checks the audit chain, and writes `replay/runs/<run_id>.jsonl`, the manifest and `replay/sample-run.json`. It prints the dollar cap first and costs a few cents.

```bash
uv run python scripts/record_run.py --task-id draftkings-revenue --max-usd 0.50 --approve-as <your name>
```
`--approve-as` records your own approval so the replay shows a finished run; leave it out to end at "awaiting approval". Copy `replay/sample-run.json` to the portfolio site and update it there.

## Cutting spend fast (in this order, stop when spend stops)
1. Revoke or lower the spend limit of the production Anthropic key in the Console. `POST /runs` then fails safely and runs end as failed.
2. Scale the Fly machine to zero (`flyctl scale count 0`) or stop it.
3. Tighten `RATE_LIMIT_RUNS_PER_HOUR` and `DAILY_SPEND_CAP_USD` (`TODO(human) RATE_LIMITS`) before turning things back on.

## Security settings
- **One machine, always on** (`auto_stop_machines = "off"`, `min_machines_running = 1`): the limits and the broker are in memory.
- **API docs are off** (`/docs`, `/redoc`, `/openapi.json` return 404 unless `API_DOCS=true`; local development only).
- **Body size** over 8 KB gets 413. Task text is capped at 2,000 characters and never logged.
- **Approvals** need `ADMIN_TOKEN` (constant-time comparison). The recorded approver is the name in `APPROVER_NAME`, never a model name.
- **Repository:** `main` only changes through a pull request with passing CI; Actions are pinned to commit SHAs; Dependabot is on.

## Not built yet
Monitoring and alerts, an incident write-up template, and a `SECURITY.md`. Until then, check the Anthropic usage page daily after launch. Record who to contact and the host's support pages here once they are chosen.

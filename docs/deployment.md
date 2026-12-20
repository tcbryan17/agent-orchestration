# Single-process deployment

This image runs one Uvicorn worker on port 8000 as UID/GID 10001. Run exactly one
always-on instance: the SSE broker, rate limits, active-run limit and daily spend
reservations live in process memory. Do not enable autoscaling or additional workers.
The SEC cache is disposable and written to `/tmp/edgar-cache`.

## Current deployment handoff

The approved SEC replay is live on GitHub Pages. The production API runs on **Render
Free**, using Docker from `main` after [PR #35](https://github.com/tcbryan17/agent-orchestration/pull/35)
squash-merged as `1343b01`. Hosting stays on free plans. OpenRouter inference is the
only approved spend. Preserve the ZDR requirement and price-first routing.

| Component | Verified | Still open |
|---|---|---|
| [Render API](https://agent-orchestration-z3qi.onrender.com/health) | Automatic deploy, `/health` HTTP 200, four `/tasks` presets, GitHub Pages CORS, and `POST /runs` preflight | Direct database login from Render and a live run |
| Neon Free | Project `agent-orchestration`, branch `production`, database `neondb`. Applied `0001_events`; checked the schema and rolled back a test insert. Verified `agent_api` can read and insert, with UPDATE and DELETE denied. `agent_retention` has SELECT and DELETE | Runtime connection from Render. Retention role password and scheduled purge still need setup |
| [Portfolio PR #15](https://github.com/tcbryan17/tcbryan17.github.io/pull/15) | Approved recording is published. The open PR adds the live panel. The Render URL is staged as a local edit in the site checkout | Verify a live run before enabling the panel publicly |

### Resume here

1. Open the latest deployment logs for the `agent-orchestration` web service. The last
   checked deployment (12:47 UTC on December 20) reached Neon over IPv4 and got
   `fe_sendauth: no password supplied`. The same log includes IPv6 routing errors,
   and Render reported the HTTP service as live. Neon idle compute wakes on demand.
   Neither the IPv6 lines nor `/health` verifies database access.
2. Under the service's **Environment**, check `DATABASE_URL` is the full Neon URL for
   the pooled `agent_api` login, including its password and TLS options. Neon generated
   a URL that psycopg parsed with a password. The stored Render value has yet to be
   verified. If Render still logs a missing password, set `PGPASSWORD` to the raw
   role password and Save and Deploy. This fallback was suggested and has yet to be
   verified. Keep credentials in Render's environment settings.
3. Confirm the new logs show no pool connection failures and verify a database-backed
   read or test run. Confirm Render has a dedicated, spend-limited `OPENROUTER_API_KEY`,
   `SEC_USER_AGENT`, and `CORS_ORIGINS=https://tcbryan17.github.io`. The suggested
   starting limits are `DAILY_SPEND_CAP_USD=1.00` and `RATE_LIMIT_RUNS_PER_HOUR=3`.
4. Smoke-test one permitted SEC preset through streaming, persisted events, and the
   private human approval step. Check that the public result and sources appear only
   after approval. Review the website PR and publish the live panel after the test.

Codex Cloud can reach Neon over its HTTPS SQL endpoint. Direct PostgreSQL DNS failed
from Codex Cloud, so its checks cannot substitute for the Render runtime test. The Neon
CLI generated a gitignored local `.env.local` with owner credentials. The earlier
`neon.ts`, npm build wrapper and Python dotenv changes remain separate local work.
Use the restricted runtime role in Render.

## Prepare

1. Provision persistent Postgres with backups, restricted network access and TLS as
   appropriate for the provider. The development `docker-compose.yml` uses a named
   volume but its default password and exposed port are for local development only.
   Back up and test restores independently of the application container.
2. Create a dedicated OpenRouter production key with a provider-side credit/spend
   limit, and set `OPENROUTER_API_KEY`. Set `SEC_USER_AGENT` to a name and contact
   email accepted by SEC EDGAR, for example `MyProject ops@example.com`. Verify ZDR tool calls on both eligible provider routes with the production key before launch.
3. Supply settings through the host's secret manager or a protected runtime env file,
   never in the image or build arguments. Set `DATABASE_URL` to a Postgres URL for
   the restricted app role. Set `CORS_ORIGINS` to the exact comma-separated browser
   origins allowed to use the API (scheme, host and port; no paths). The default is
   `https://tcbryan17.github.io`; set it explicitly for your deployment. CORS is a
   browser policy, not authentication. Leave `API_DOCS=false` for public deployments.
4. Set `RATE_LIMIT_RUNS_PER_HOUR` and `DAILY_SPEND_CAP_USD` to suitable limits
   (defaults 5 per IP per hour and $5 per UTC day). Per-run budget checks are estimates;
   the provider key limit is the independent backstop. Set a strong
   `ADMIN_TOKEN` and an `APPROVER_NAME` for the human reviewer. Leave `RUN_API_TOKEN`
   unset to disable free-text runs. All tasks in `demo_tasks.toml` are public via the API.

## Build and initialize

From the repository root:

```sh
docker build -t agent-orchestration:local .
```

Apply migrations before starting the API. Use a separate privileged migration URL,
provided securely in a protected env file containing `DATABASE_URL`; do not use the
app role for migrations. For example (replace the path):

```sh
docker run --rm --env-file /secure/path/migration.env \
  agent-orchestration:local python -m agent_orchestration.db.migrate
```

Connect as the database owner and create separate login roles using your provider's
secure procedure. After migration, grant the app role schema usage and `SELECT, INSERT`
on `events`, and grant the separate retention role schema usage and `SELECT, DELETE` on
`events`. Neither should own the table or inherit broader privileges. For example,
substitute the actual schema and role names using SQL identifiers:

```sql
GRANT USAGE ON SCHEMA public TO app_role, retention_role;
GRANT SELECT, INSERT ON public.events TO app_role;
GRANT SELECT, DELETE ON public.events TO retention_role;
```

Review inherited and PUBLIC grants as well. Repeat grants for future migrations as
needed. The API does not migrate automatically.

## Run and operate

Put runtime settings, including the restricted `DATABASE_URL`, in a protected env file
outside the build context. An example local launch, reachable only on the host:

```sh
docker run -d --name agent-orchestration --restart unless-stopped \
  --env-file /secure/path/runtime.env \
  --read-only --tmpfs /tmp:rw,nosuid,nodev,size=256m \
  --cap-drop ALL --security-opt no-new-privileges \
  -p 127.0.0.1:8000:8000 agent-orchestration:local
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/tasks
```

Use a TLS-terminating reverse proxy for public traffic; configure it to support SSE,
including disabling response buffering and allowing long-lived connections. The image
uses `--no-proxy-headers`: Uvicorn must not rewrite the peer address before the app
applies its own `X-Forwarded-For` hop counting. For direct access set
`TRUSTED_PROXY_HOPS=0`. Behind a proxy, set it to the exact number of trusted proxies
that append to the header; ensure only those proxies can reach the app and that they
sanitize or append forwarding headers correctly. Too many hops allows spoofed client
addresses; too few can rate-limit all visitors together. Add edge rate limiting.

Schedule retention separately using the retention role, with `RETENTION_DATABASE_URL`
in its own protected env file and `RETENTION_DAYS` (default 30). The dry run lists the
count before deletion; remove `--dry-run` only when the policy is confirmed:

```sh
docker run --rm --env-file /secure/path/retention.env --read-only \
  --tmpfs /tmp:rw,nosuid,nodev,size=256m --cap-drop ALL \
  --security-opt no-new-privileges agent-orchestration:local \
  python scripts/purge_runs.py --dry-run
```

Monitor provider spend, errors, availability, database capacity and backups. The
`/health` endpoint only reports process health; it does not verify Postgres, SEC or
OpenRouter. Restarting loses in-memory limits and reservations, and can interrupt
active runs and streams; Postgres preserves recorded events, not running work. SSE
clients can reconnect for stored events, but there is no distributed broker or automatic
recovery of interrupted work. Daily and per-run estimates can differ from actual bills,
so neither is a guaranteed billing ceiling. The provider limit and edge controls remain
necessary even with a single instance. Run history can contain sensitive task text and
persists until purged; configure retention and access accordingly.

## Connect the portfolio

Set the Agents project's `links.api` in the portfolio's `projects.js` to the HTTPS API
origin. Until then visitors see the recording. Check the panel from the allowed site
origin and verify progress, rate limiting, and the recorded fallback.

The return link contains a public run UUID. An operator can read the trace at
`GET /runs/{id}/events` with the admin bearer token in a private client. Review the
finish draft and underlying SEC evidence, then use the summary's `pending_approval_id`
to POST `{"approved":true,"note":"Reviewed against filings"}` or a denial with
`approved` set to false to `/runs/{id}/approvals/{request_id}` with the same
credentials. Keep credentials outside browser code. Reopen the link to verify the
outcome. The public panel never performs approval.

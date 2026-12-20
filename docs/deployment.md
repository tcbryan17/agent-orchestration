# Single-process deployment

This image runs one Uvicorn worker on port 8000 as UID/GID 10001. Run exactly one
always-on instance: the SSE broker, rate limits, active-run limit and daily spend
reservations live in process memory. Do not enable autoscaling or additional workers.
The SEC cache is disposable and written to `/tmp/edgar-cache`.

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

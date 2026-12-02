# 0006. Hosting for the public demo

- **Status:** Proposed
- **Date:** 2026-12-02

*Written by Claude at the owner's request (2026-12-02); the decision is the owner's.*

## Context
The API (Phase 6) streams a run live over SSE and keeps three things in process memory: the SSE broker, the per-IP rate limits and the daily spend cap (ADR 0005). It needs Postgres for run history, outbound HTTPS to Anthropic and the SEC, and one always-running process. The sibling project `multimodal-doc-rag` already chose Fly.io for the API and Neon for Postgres (its ADR 0021). The portfolio site is static and calls this API from the browser, so it needs HTTPS and a CORS allowlist.

Constraints that matter:
- **One machine.** With two, a viewer could connect to a machine that is not running the run, and each machine would have its own rate limit and spend cap.
- **Always on.** A host that sleeps idle forgets the in-memory spend cap and rate limits, so a visitor gets a fresh cap after every idle period.
- **Long-lived responses.** SSE streams last a minute or more. The host must not cut idle-looking responses early.
- **Cost.** A few dollars a month at most, plus the Anthropic spend.

## Options considered
- **Fly.io (API) + Neon (Postgres).**
  - Pros: the same pattern as `multimodal-doc-rag`, so one runbook and one set of habits across the portfolio. A machine can be pinned always-on. Fly passes SSE through. Neon has a free tier and standard Postgres.
  - Cons: two accounts and two dashboards. Neon scales to zero when idle, so the first query after a pause is slower. Fly's machine is billed whether or not anyone visits.
- **Render (web service + managed Postgres).**
  - Pros: one dashboard, simple deploy from a Dockerfile.
  - Cons: the free web tier sleeps when idle (breaks the in-memory caps), and the paid always-on tier plus its Postgres costs more than the Fly and Neon pair. A different pattern from the other project.
- **A small VM (any provider) running Docker Compose.**
  - Pros: full control; the Postgres can live on the same box; cheapest at steady load.
  - Cons: the owner patches the operating system, firewall and TLS themselves. Most to explain and most to get wrong. Not a pattern shared with the other project.

## Decision
Owner to decide. TODO(human) HOSTING: choose Fly.io + Neon, Render, or a VM. The files in the repo (`Dockerfile`, `fly.toml`, `docs/deployment.md`) assume the recommendation and are templates until this record is accepted.

## Why
Recommendation: **Fly.io + Neon**, one always-on machine.
- One pattern for the portfolio means one thing to learn, document and defend in an interview (ADR 0021 of `multimodal-doc-rag` records the reasoning once).
- The memory-resident design (ADR 0005) fits exactly one always-on machine, and Fly lets us say so in config (`min_machines_running = 1`, `auto_stop_machines = "off"`).
- Trade-offs accepted: two vendors, and a small fixed monthly cost for the machine.

## Consequences
- The deploy runs exactly one machine. Scaling out needs a shared broker (for example Postgres `LISTEN/NOTIFY`) and a shared limiter first, which means a new ADR that supersedes 0005 in part.
- Production uses its own Anthropic key with its own spend limit, separate from the key used for evals and recording, so abuse or a revoked key never stops development.
- The app role gets `SELECT` and `INSERT` on `events` only; a separate retention role deletes (ADR 0005). Neon roles are created by the owner (`docs/deployment.md`).
- Revisit if traffic outgrows one small machine, if Neon's cold starts hurt the demo, or if the hosting cost stops being a few dollars.

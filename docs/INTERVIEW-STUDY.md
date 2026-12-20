# Interview study outline

The original exercises asked the owner to implement the core concepts. Those implementations
now have acceptance tests. Use this outline when creating the interactive notes and doing the
code walkthrough later. The linked guides preserve the original alternatives and questions.

| Topic | Start in the code | Decision to explain | Alternatives to compare |
|---|---|---|---|
| C1 · Agent loop and provider adapter | [loop.py](../src/agent_orchestration/loop.py), [llm.py](../src/agent_orchestration/llm.py) | Run tools in call order, correlate IDs, and stop visibly on truncation. Keep provider request shapes at the boundary. | Parallel tools, continuation after truncation, direct provider SDK, agent framework |
| C2–C4 · Tools and trust | [dispatch.py](../src/agent_orchestration/tools/dispatch.py), [schemas.py](../src/agent_orchestration/tools/schemas.py), [untrusted.py](../src/agent_orchestration/tools/untrusted.py) | Allowlist tools, constrain arguments, validate locally, and label untrusted results. | Free-form arguments, schema-only validation, separate data channels |
| C5–C6 · Delegation and state | [supervisor.py](../src/agent_orchestration/supervisor.py), [state.py](../src/agent_orchestration/state.py) | Give workers a fresh conversation and narrowly scoped context. Keep explicit run transitions. | Shared history, transcript projection, event-sourced state |
| C7 · Cost and rate limits | [guardrails.py](../src/agent_orchestration/guardrails.py), [pricing.py](../src/agent_orchestration/pricing.py), [ratelimit.py](../src/agent_orchestration/ratelimit.py) | Start with 30 calls, $0.50 estimated spend and two revisions per run, plus five starts an hour per IP and $5 per UTC day. Reconcile with billed usage when available. | Provider token counting, per-agent budgets, durable rate limits, a key-level credit limit |
| C8–C10 · Review and release | [reviewer.py](../src/agent_orchestration/reviewer.py), [approval.py](../src/agent_orchestration/approval.py), [policy.py](../src/agent_orchestration/policy.py) | At the revision cap, block hard policy or provenance failures and send eligible drafts to human review. Bind approval to the report and expire it after seven days. | Fail every run at the revision cap, approve every step, extend expiry, use a calibrated policy classifier |
| C11 · Provenance and audit | [provenance.py](../src/agent_orchestration/provenance.py), [audit.py](../src/agent_orchestration/audit.py), [store.py](../src/agent_orchestration/store.py) | Check figures against tool results, chain canonical events, and purge whole runs after 30 days by default. | Structured citation IDs, anchored or signed checkpoints, per-event redaction, different retention periods |
| C12 · Eval design and prompts | [rubric.py](../src/agent_orchestration/evals/rubric.py), [systems.py](../src/agent_orchestration/evals/systems.py), [prompts](../prompts) | Use one deterministic scoring rubric for the team and the baseline, skip unverified ground truth, and keep prompt hashes for later comparisons. | A calibrated model judge, human grading, hybrid scoring, paired prompt ablations |
| API, replay and hosting | [api.py](../src/agent_orchestration/api.py), [record_run.py](../scripts/record_run.py), [storage ADR](decisions/0005-run-history-storage.md) | Follow a run through SSE and Postgres, then verify the chain before exporting replay. Instance-local SSE and rate limits constrain deployment to one process. | Polling, WebSockets, a shared broker and limiter, an always-on Fly.io service with Neon, Render, or a managed VM |

## Live demo walkthrough

- Trace a preset from the portfolio’s `agents.js` through `POST /runs`, then follow
  `_frame` and `_stream` in [api.py](../src/agent_orchestration/api.py). Explain why a
  reconnect resumes from the last sequence number and why retrying the POST could spend twice.
- Follow the pending and finished summaries. The browser receives fixed role and verdict
  labels. [report_filings](../src/agent_orchestration/provenance.py) selects SEC identifiers
  after approval. Form and date matches help a reader verify a filing, while attribution of
  individual amounts still needs checking.
- In the DraftKings preset, compare exact USD amounts from SEC XBRL with year-over-year
  rates backed by calculator events. Explain why a table heading like “USD million” does
  not scale each cell for the figure matcher, and why an inline calculation does not
  establish provenance. Using exact USD keeps the units explicit in the live demo.
- Compare the calculator's audit event with its model-facing result. In the live DraftKings
  trace the calculator succeeded, but the analyst reported seeing `[PHONE]` in the echoed
  operands and retried until the turn cap. Returning the result alone removes the echo, while
  the private trace retains the expression for provenance and audit.
- Compare the recorded synthetic case to the single-agent baseline. Both got the answer
  right. What evidence would justify the team's extra calls? The separate reviewer challenge
  measured one specific error and did not test the baseline on that challenge.

## Walkthrough plan

1. Trace a preset run from `POST /runs` to the approval request, using the events and their parent IDs.
2. Step through one two-tool OpenRouter response. Predict the next request, then compare the prediction with `tests/test_openrouter.py`.
3. Change one variable at a time. Try a low budget, malformed arguments, a truncated response, and an unsupported figure. Explain the event trace and release outcome in each case.
4. Compare the team and single-agent baseline on the same verified tasks. Explain what the deterministic rubric measures and where it can award an incorrect report a pass.
5. Rehearse trade-offs and follow-up questions from the [concept guides](concepts/). Turn these exercises into interactive notes when the study session starts.

## Evidence for a later session

- Verify filing-based eval fixtures against a pinned fiscal year and accession number. The fixture values in t01 are synthetic and the eight filing-based cases remain excluded from live scoring until verified.
- Compare the team and the baseline on a case that exercises evidence handoffs and reviewer correction. Check both the trace and the final answer. Record a replay from an approved run before publishing it on the portfolio site.
- Verify external claims against current sources before deployment, including vendor data handling, hosting costs and regulatory obligations. The [controls map](governance/controls-map.md) records the current implementation evidence.

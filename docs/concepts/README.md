# Concept guides

These are the twelve concepts of the project. By default you type them yourself and Claude only sets up the code around them. On 2026-12-02 you asked Claude to build everything and leave only what you would likely change, so all twelve are now implemented. Each guide keeps its options table and interview questions and has a "What was chosen" section. The interview answers are still yours to write, and the places where your judgement matters are marked `TODO(human)` (list at the bottom).

| Concept | Title | Stub location | Phase | Status |
|---|---|---|---|---|
| [C01](c01-agent-loop.md) | The agent loop | `src/agent_orchestration/loop.py: run_agent` | 2 | implemented by Claude (2026-12-02) |
| [C02](c02-tool-dispatch.md) | Tool dispatch | `src/agent_orchestration/tools/dispatch.py: dispatch` | 3 | implemented by Claude (2026-12-02) |
| [C03](c03-tool-schema.md) | Tool schema design | `src/agent_orchestration/tools/schemas.py: edgar_schema` | 3 | implemented by Claude (2026-12-02) |
| [C04](c04-untrusted-tool-output.md) | Untrusted tool output | `src/agent_orchestration/tools/untrusted.py: wrap_result` | 3 | implemented by Claude (2026-12-02) |
| [C05](c05-supervisor-handoff.md) | Supervisor handoff | `src/agent_orchestration/supervisor.py: delegate` | 4 | implemented by Claude (2026-12-02) |
| [C06](c06-run-state.md) | Run state | `src/agent_orchestration/state.py: RunState` | 4 | implemented by Claude (2026-12-02) |
| [C07](c07-budget-guardrails.md) | Budget guardrails | `src/agent_orchestration/guardrails.py: check_budget` | 5 | implemented by Claude (2026-12-02) |
| [C08](c08-reviewer-loop.md) | Reviewer loop | `src/agent_orchestration/reviewer.py: review, next_step` | 5 | implemented by Claude (2026-12-02) |
| [C09](c09-human-approval.md) | Human approval gate | `src/agent_orchestration/approval.py` | 5 | implemented by Claude (2026-12-02) |
| [C10](c10-content-policy.md) | Content policy | `src/agent_orchestration/policy.py: check_policy` | 5 | implemented by Claude (2026-12-02) |
| [C11](c11-audit-provenance.md) | Audit trail and provenance | `src/agent_orchestration/audit.py: chain_hash, canonical_bytes, verify_chain; src/agent_orchestration/provenance.py: check_claims` | 4-6 | implemented by Claude (2026-12-02) |
| [C12](c12-eval-rubric.md) | Eval rubric | `src/agent_orchestration/evals/rubric.py: score` | 7 | implemented by Claude (2026-12-02) |

## How to use a guide
1. Read the guide and the "What was chosen" section. Make sure you can explain each option, and why Claude's pick beat the others, in your own words.
2. If you disagree, change the code and write an ADR (see `docs/decisions/README.md`); never edit an accepted record.
3. Run `uv run pytest tests/concepts`. The tests check invariants and the chosen option, so passing does not prove the choice is right for you.
4. Write your own answers to the interview questions at the bottom of the guide.
5. Keep `docs/governance/controls-map.md` honest: a row says "implemented" only where code and tests exist.

Every concept has its tests in `tests/concepts/`, all switched on.

## Left for the owner
Everything below is a default that works. Change it only if you disagree. Each marker is a non-blocking comment `TODO(human) <ID>: <decision>. Options: ... Default: ...`. Find them all with `grep -rn "TODO(human)" src prompts .env.example fly.toml docs`.

| Marker | Where | The decision | Default shipped |
|---|---|---|---|
| `LIMITS` | `src/agent_orchestration/guardrails.py:23` | Risk per run: turns, dollars, revisions | 30 model calls, $0.50, 2 revisions |
| `MAX_TOKENS` | `src/agent_orchestration/loop.py:86` | What to do when an answer is cut off | fail loudly |
| `POLICY_RULES` | `src/agent_orchestration/policy.py:9` | Which phrases count as a tip or inducement (check the current UK gambling advertising rules yourself) | the short regex lists |
| `POLICY_ACTION` | `src/agent_orchestration/policy.py:78` | Block versus flag | tips block, inducements flag |
| `MAX_REVISIONS_OUTCOME` | `src/agent_orchestration/reviewer.py:195` | What happens at the revision cap | escalate to a person |
| `APPROVAL_TTL` | `src/agent_orchestration/approval.py:20` | How long an approval request waits | 7 days |
| `APPROVAL_POINTS` | `src/agent_orchestration/approval.py:69` | Where a person must sign off | before publishing, and on escalation |
| `PROMPTS` | `prompts/supervisor.md:1`, `prompts/reviewer.md:1` | Tune the prompts with eval evidence | the drafted prompts |
| `RETENTION` | `src/agent_orchestration/config.py:54`, `.env.example:36` | Days of run history kept | 30 |
| `RATE_LIMITS` | `src/agent_orchestration/config.py:44`, `.env.example:31` | Runs per hour per IP, dollars per day | 5 an hour, $5 a day |
| `JUDGE` | `src/agent_orchestration/evals/rubric.py:24` | Add a calibrated LLM judge for quality and citation | none; numbers and policy only |
| `HOSTING` | `docs/decisions/0006-public-demo-hosting.md:29`, `fly.toml:2` | Accept or replace the hosting proposal | Fly.io + Neon recommended |

Also yours, with no marker in code:
- **Eval ground truth.** Verify the values in `evals/tasks/t01` to `t08` against SEC filings and set `verified = true` (`evals/README.md`). t01 holds numbers from the synthetic test fixture; replace them with live filing values. Check the behaviour rules of t09 to t12.
- **The first live run and the recording.** `uv run python scripts/record_run.py` (a few cents), then copy `replay/sample-run.json` to the portfolio site and update the site.
- **Deployment.** Accept ADR 0006, then follow `docs/deployment.md`. The Dockerfile has not been built yet.
- **ADR 0005's Why.** Claude wrote the Why and Consequences sections; review them.
- **Governance review.** Rate the risk register, check every "to verify" clause number, and review the drafted system card.
- **Interview answers** at the bottom of each concept guide (C1 to C12).

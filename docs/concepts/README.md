# Concept guides

All twelve concepts are implemented. The guides explain the alternatives and link to code
and acceptance tests. The [interview study outline](../INTERVIEW-STUDY.md) records the
decisions and the code paths to revisit in a future interactive walkthrough.

| Concept | Title | Implementation | Phase | Status |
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

Read the decision and alternatives, then step through the implementation with the matching
test in `tests/concepts/`. Run `uv run pytest tests/concepts` to check all twelve concepts.
Use the interview questions in each guide to prepare the later walkthrough.

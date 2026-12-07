# C09. Human approval gate

- **Stub:** `src/agent_orchestration/approval.py` (Phase 5)
- **Status:** implemented by Claude at the owner's request (2026-12-02)
- Claude wrote this at the owner's request (2026-12-02); the interview questions are still yours to answer.

## The question

When must a person say yes before a result counts as final? And how does a run pause for that decision and carry on afterwards, given the run is a process that normally goes straight through?

## Where it sits

```
writer/reviewer done --> [gate] --pause--> awaiting_approval --API: approve/reject--> resume | stop
```

## Options

These are the options Claude has found. The list is not exhaustive and none is recommended: you choose, then you must be able to say why.

| Option | How it works | Pros | Cons | When you'd pick it |
|---|---|---|---|---|
| Gate only before publish | One approval before the deliverable is marked published | Light; matches the plan | Intermediate mistakes are not caught | Public demo with a single output |
| Also on guardrail trips | A human is asked when a cap or policy check fires | Human judges the edge cases | Needs someone to respond | Runs where stopping loses a lot of work |
| Every handoff | Approve each delegation | Maximum control | Not automation any more; slow | Training or high-risk settings |
| Pause and resume via API | Run state is saved; `POST /runs/{id}/approve` resumes it | Fits the SSE and Postgres design | Needs saved state (C6) and timeouts | Anything beyond a simple script |

## What the tests check

`tests/concepts/test_c09_human_approval.py`. These tests check invariants that any option must keep. They do not care which option you pick. They run now. Further tests check the chosen option.

`tests/concepts/test_c09_human_approval.py` checks, for any option you pick:

- `test_request_is_recorded_in_the_log`
- `test_decision_records_who_decided`
- `test_a_request_cannot_be_resolved_twice`


Add one test of your own for the choice you made.

## What was chosen

Sign-off before publishing and on escalation (option B), not before every handoff.

- `request_approval` records an APPROVAL event with the SHA-256 of the deliverable (the decision is bound to that exact text) and an expiry (`APPROVAL_TTL`, 7 days). The run stops as `awaiting_approval`; state is rebuilt from the log (C6), so it survives a restart.
- `resolve_approval` refuses an empty or model-like approver (anything starting with "claude"), an unknown request, a second resolution (`ApprovalError`), and an expired request (recorded as "expired"). A denial ends the run as failed with no automatic revision. The approver is recorded here; the API (Phase 6) verifies who they are.
- Trades away: a person is needed for every published report, and an unanswered request expires. Left for the owner: `APPROVAL_POINTS` and `APPROVAL_TTL`.

## Questions an interviewer might ask

1. What does a human approval add that the reviewer agent does not?
2. What does the approver actually see? Can they spot a hidden problem?
3. What happens if nobody answers?
4. How does the run pause and resume without losing state?
5. Could an approver be overwhelmed into rubber-stamping? What do you do about it?

## Governance link

EU AI Act: Art. 14 human oversight (voluntary here; it applies to high-risk systems). NIST AI RMF: GOVERN (accountability) and MANAGE. NIST AI 600-1: human-AI configuration (automation bias). ISO/IEC 42001: human oversight and responsible use (Annex A number to verify). GDPR Art. 22 is not engaged: no decisions about people.

Framework references name the area, not an exact clause, unless sure. Check the exact wording before you quote one.

## Write an ADR if

You make approval part of the run's lifecycle (pause and resume), because Phase 6's API and the data model depend on it.

Use the template in `docs/decisions/README.md`, include the options you rejected, and never edit an accepted record.

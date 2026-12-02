# System card

*A plain description of the system for a reader who has not seen the code. Drafted 2026-12-02 after Phases 2 to 8 were built; the evaluation section stays empty until the owner has verified the ground truth and run the evals. Keep claims small and checkable. Do not describe anything that is not built. Owner to review.*

## Intended use
Analysis of public company filings, for example comparing the finances of Premier League clubs and sports-betting operators. It produces a written comparison with sources. It is **not** investment advice and **not** betting advice or tips.

## Users
- **Portfolio visitors** start one of three preset tasks (`demo_tasks.toml`). They are limited per IP (default 5 runs an hour) and by a daily dollar cap across all runs (default $5), both in process memory.
- **Allowlisted visitors** can send their own task text (up to 2,000 characters) with a bearer token. Without a configured token free text is off.
- **The owner** approves or denies each finished report with a separate admin token. Nothing is published without that answer.

## Out-of-scope uses
- Investment, trading or betting decisions.
- Any use that needs figures to be guaranteed correct.
- Analysis of private individuals.
- *Add others as you find them.*

## Models
Claude Haiku 5.5 (`claude-haiku-5-5`) for every agent, per ADR 0002. Any upgrade is per agent, on eval evidence, with its own ADR.

| Agent | Model | Prompt version | Notes |
|---|---|---|---|
| Supervisor | claude-haiku-5-5 | `prompts/supervisor.md` (hash in each run's manifest) | plans, delegates, calls `finish` |
| Researcher | claude-haiku-5-5 | `prompts/researcher.md` | tool: `edgar_company_facts` |
| Analyst | claude-haiku-5-5 | `prompts/analyst.md` | tools: `calculator`, `build_table` |
| Writer | claude-haiku-5-5 | `prompts/writer.md` | no tools |
| Reviewer | claude-haiku-5-5 | `prompts/reviewer.md` | runs inside `finish`; answers through `submit_verdict` |

Each run records the exact prompt hashes, models, limits and git commit in its manifest (`manifest.py`).

## Data sources
SEC EDGAR XBRL (live): the only data source built so far. The tool returns parsed numbers with filing references, never filing text. The human-verified club dataset from Companies House accounts (Stage 2) does not exist yet. See `data-card.md` and ADR 0004.

## Evaluation
Not measured yet. There are 12 tasks (`evals/tasks/`) and a single-agent baseline for comparison, scored by numbers at their written precision plus a betting-tip check (C12). The ground truth for eight tasks is still `TODO(owner)` and the runner skips every unverified task, so no success rate exists. *To fill: tasks run, success rate, cost per task, turns per task, baseline comparison, known failure cases, a link to the report.* With 12 tasks one task is 8 percentage points, so small differences are noise.

## Limitations
*Known so far: accounting standards differ (US GAAP, IFRS, probably FRS 102; to verify); fiscal years differ; club data can lag by up to about 10 months; Haiku 5.5 may make planning errors; extraction accuracy of the club dataset is measured, not perfect.*

## Human oversight
- **Release gate (C8, C10, C11).** Before a report can be submitted, a content policy check blocks betting tips, a provenance check requires every figure to match a tool result at its written precision, and an independent reviewer model checks the rest. A failed check sends the report back for revision, up to a cap (default 2), then to a person.
- **Approval (C9).** A report is only published after a named person approves it. The approval is bound to the exact text (by hash) and cannot come from a model name. A request expires after 7 days (`TODO(human) APPROVAL_TTL`); an expired or denied request ends the run as failed.
- **Limits (C7).** One cap per run for model calls (default 30) and dollars (default $0.50), checked before each call against the worst case. A breach stops the run; nothing lifts it mid-run.
- **Not built yet.** Monitoring and alerting on the deployed service.

## AI disclosure
Users must be told they are interacting with an AI system, and the report must be marked as AI-generated (EU AI Act Art. 50 transparency; owner to verify the exact obligations against the Act's text). Every run response from the API carries the notice "AI-generated; figures are drawn from SEC XBRL filings and may contain errors. Not financial or betting advice." (`api.py`, tested). The portfolio site's UI must show it too; that part is not built.

## Risk tier
The likely EU AI Act tier is limited risk (transparency duties only). Financial analysis of company filings does not appear to be an Annex III use. The Annex III creditworthiness item concerns natural persons, not companies. **Owner to verify against the Act's text.** This is not legal advice.

## Change log
| Date | Change | Link |
|---|---|---|
| 2026-12-02 | Drafted after Phases 2 to 8; evaluation section empty | |

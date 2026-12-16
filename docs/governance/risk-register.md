# Risk register

The ratings estimate residual risk for the preset-task demo. Revisit them after live evals and before opening access to user-supplied tasks.

NIST AI 600-1 category names used here: Confabulation, Information Integrity, Information Security, Data Privacy, Value Chain and Component Integration, Intellectual Property, Harmful content areas. Check the exact names against the document.

| ID | Risk | NIST AI 600-1 category | Likelihood | Impact | Controls (concept IDs) | Owner | Status |
|---|---|---|---|---|---|---|---|
| R-001 | Fabricated figures: the report states a number no tool returned, or a wrong one | Confabulation | Medium | Medium | C8, C11, C12 | Toby | open (provenance check built; accuracy not yet measured) |
| R-002 | Prompt injection via filings or the task text: text tries to steer an agent | Information Security | Medium | High | C2, C4, C10 | Toby | open (tools return numbers only; task-text injection items t10 to t12 not yet run) |
| R-003 | Runaway cost: a loop or a public visitor burns the API budget | Information Security (abuse); Value Chain | Medium | Medium | C1, C7, C9 | Toby | open (per-run caps, rate limit and daily cap built; the provider key's own limit is a deployment step) |
| R-004 | Betting-tip content: the report reads as tips, inducements or investment advice | Information Integrity; harmful content | Low | Medium | C8, C10 | Toby | open (patterns are a short list; a negated mention is allowed, a known gap) |
| R-005 | Personal data in traces: director names, pay or a visitor's task text end up in logs or prompts | Data Privacy | Medium | High | C4, C5, C11 | Toby | open (tools return numbers only; task text is stored until retention purges it, 30 days by default) |
| R-006 | Third-party model change: the provider updates or retires a model and behaviour or price shifts | Value Chain and Component Integration | Medium | Medium | C12 | Toby | open |
| R-007 | Copyrighted report text: outputs reproduce text from copyrighted reports (e.g. industry reports) | Intellectual Property | Low | Medium | C10 | Toby | open |
| R-008 | Unaligned fiscal years or accounting standards produce a misleading comparison | Confabulation; Information Integrity | Medium | Medium | C8 | Toby | open |
| R-009 | A visitor's own run or one machine's restart resets the in-memory rate limits and spend cap | Information Security (abuse) | Medium | Medium | C7 | Toby | open (an always-on machine reduces idle resets, and a provider credit limit caps exposure across restarts) |
| R-010 | A report is approved without being read, so a wrong figure is published | Information Integrity; Confabulation | Low | Medium | C9, C11 | Toby | open (the approver sees the hash-bound text; whether the owner reads it is a habit, not a control) |

## Rating guide
- **Likelihood:** Low = unlikely in the demo's life; Medium = could happen; High = expect it.
- **Impact:** Low = a wrong demo answer; Medium = misleading output reaches a visitor; High = financial loss, legal exposure or a leak.

## Notes
- **R-001 and R-008.** Numeric matching finds unsupported figures but cannot guarantee that a supported figure was assigned to the correct company or period.
- **R-002.** The EDGAR tool returns structured facts. Task text still reaches the model, and a successful attack could influence tool calls or report content.
- **R-003 and R-009.** Limits bound ordinary runs. Concurrent work, restarts and estimated provider prices leave residual cost exposure.
- **R-004.** Preset tasks ask for financial analysis. The release policy and approval gate reduce exposure, while pattern matching has limited coverage.
- **R-005.** Preset tasks use company data. An allowlisted user can still submit personal data that reaches OpenRouter and stays in the run history until purge.
- **R-006.** Routing and model availability can change independently of the repo. Compare live quality and pricing after a route change.
- **R-007.** The source tool returns numeric facts rather than passages. A generated resemblance or a user-supplied passage can still appear.
- **R-010.** Approval binds to the report text, while the quality of the review depends on the approver reading the evidence.

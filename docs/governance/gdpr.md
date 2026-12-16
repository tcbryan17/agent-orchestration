# GDPR notes

*This covers both EU GDPR and UK GDPR with the Data Protection Act 2018, because you work in Europe and London. The rules are close but not identical; mark where they differ once you have checked. This is a working template, not legal advice. Everything marked "to confirm" or "to verify" needs checking against the law or a qualified adviser.*

## Record of processing
*Art. 30 asks for a record like this. A small project may be exempt from some duties; confirm whether that applies.*

| Data category | Purpose | Lawful basis | Retention | Where stored |
|---|---|---|---|---|
| Director data from filings (names, pay) | Financial analysis of public companies | Art. 6(1)(f) legitimate interests (to confirm) | to decide | EDGAR fixtures in repo (example); model prompts at the provider |
| Visitor task text | Run the task the visitor asked for | Art. 6(1)(f) (to confirm) | to decide | Run events in Postgres |
| IP addresses for rate limiting | Prevent abuse and cost overruns | Art. 6(1)(f) (to confirm) | to decide (short) | Rate limiter memory or host logs |
| Run events and audit log | Trace and audit runs | Art. 6(1)(f) (to confirm) | to decide | Postgres |
| Eval reports | Measure quality | Art. 6(1)(f) (to confirm) | to decide | Repo / CI artifacts |

## Legitimate interests assessment
*Three parts. Write full sentences.*

**Purpose.** What is the interest? *(Example: demonstrating an AI engineering system using public filings.)*

**Necessity.** Could the purpose be met with less personal data? *(Link to the minimisation notes below.)*

**Balancing.** What would a person reasonably expect? What is the effect on them? What safeguards reduce it?

## Data minimisation notes
- **C2:** which tools return personal data, and can they return less?
- **C4:** should director names and pay reach the model at all? Extract only the figures needed.
- **C5:** what is passed between agents, and does it include personal data?
- **C11:** keep personal data out of chained fields (see the erasure tension below).

## Retention
| Data | Retention period | Reason | Deletion method |
|---|---|---|---|
| Run events (including visitors' task text) for the public demo | 30 days by default (`RETENTION_DAYS`; `RETENTION`) | Storage limitation, Art. 5(1)(e): the demo only needs recent runs | `scripts/purge_runs.py` deletes whole runs older than the period, using a separate database role (the app role has no `DELETE`, ADR 0005). Each run is its own hash chain, so deleting it breaks no other. Task text is never written to application logs. |

## Data subject rights procedure
The project owner handles requests. Ask for the run reference and verify the requester
through the channel used to issue access. Request the minimum additional evidence needed.
Record receipt, the decision and the response date. Use one month as the response target and
confirm the applicable deadlines and extensions before offering public access.

| Right | Procedure |
|---|---|
| Access (Art. 15) | Locate the run by its ID. Review its stored events and report, redact other people's data, and deliver the requester's data through a private channel. |
| Rectification (Art. 16) | Check which task or report contains the error. Withdraw or correct any published copy and, where appropriate, run the corrected task under a new ID. Preserve the original chain until its run is deleted. |
| Erasure (Art. 17) | Delete the whole affected run using the separate retention role, then check whether a replay, backup or downstream provider copy also needs handling. Verify that the API no longer retrieves the run. |
| Objection (Art. 21) | Record the objection, suspend further processing for the disputed purpose while it is assessed, and communicate the outcome and any remaining retention. |

Each run has its own hash chain. Deleting the whole run leaves other chains verifiable.
The EDGAR tool returns structured financial facts. Visitor-supplied text can still contain
personal data. Provider-side deletion and backup retention require separate verification.

## DPIA screening (Art. 35)

| Screening question | Provisional answer for this demo |
|---|---|
| Large-scale processing of personal data? | The preset tasks analyse four companies' filings. Allowlisted free text could change the data profile or volume. |
| Special category data? | Outside the intended use. A free-text visitor could still submit it. |
| Automated decisions with legal effect on people? | The application produces company briefings and routes them for human approval. It makes no eligibility or comparable decisions about people. |

Reassess the screening before public launch and if access, scale, data sources or uses change.
The applicable regulatory guidance and OpenRouter routes still need verification.

## International transfers
Prompts go through OpenRouter to the routed inference provider. Record the transfer mechanism and the provider's data processing terms: whether a data processing agreement applies, which standard contractual clauses or adequacy decision (for example the EU-US Data Privacy Framework) covers the transfer, and whether the UK addendum applies. All to verify against the provider's current terms. Also record where Postgres and the host run.

## Not legal advice
This document is a learning aid. Before running a public service that handles visitors' data, check these points with a qualified adviser or the ICO and your EU regulator's guidance.

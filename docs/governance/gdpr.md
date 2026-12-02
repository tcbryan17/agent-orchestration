# GDPR notes

*This covers both EU GDPR and UK GDPR with the Data Protection Act 2018, because you work in Europe and London. The rules are close but not identical; mark where they differ once you have checked. This is a working template, not legal advice. Everything marked "to confirm" or "to verify" needs checking against the law or a qualified adviser.*

## Record of processing
*Art. 30 asks for a record like this. A small project may be exempt from some duties; confirm whether that applies.*

| Data category | Purpose | Lawful basis | Retention | Where stored |
|---|---|---|---|---|
| Director data from filings (names, pay) | Financial analysis of public companies | Art. 6(1)(f) legitimate interests (to confirm) | Not collected: the EDGAR tool returns parsed numbers only, so no filing prose reaches the model or the logs | Nowhere by design |
| Visitor task text | Run the task the visitor asked for | Art. 6(1)(f) (to confirm) | 30 days by default (`TODO(human) RETENTION`) | Run events in Postgres; sent to Anthropic in prompts; never written to application logs |
| IP addresses for rate limiting | Prevent abuse and cost overruns | Art. 6(1)(f) (to confirm) | In process memory for one hour; lost on restart. The host's own request logs may keep them: to check at deployment | Rate limiter memory; host logs (to check) |
| Run events and audit log | Trace and audit runs | Art. 6(1)(f) (to confirm) | 30 days by default, whole runs at a time | Postgres (or memory when no database is configured) |
| Eval reports | Measure quality | Art. 6(1)(f) (to confirm) | to decide | Repo / CI artifacts |

## Legitimate interests assessment
*Three parts. Write full sentences.*

**Purpose.** What is the interest? *(Example: demonstrating an AI engineering system using public filings.)*

**Necessity.** Could the purpose be met with less personal data? *(Link to the minimisation notes below.)*

**Balancing.** What would a person reasonably expect? What is the effect on them? What safeguards reduce it?

## Data minimisation notes
- **C2:** the EDGAR tool takes an enum company and metric and returns numbers and filing references only; no tool returns names or pay.
- **C4:** filing prose never reaches the model (parsed numbers only), which also keeps directors' names out. Results that do reach it are wrapped and marked as data.
- **C5:** only the brief and the named earlier results cross between agents, by value. A worker never sees the supervisor's history.
- **C11:** events hold task text and tool numbers; each run has its own chain so erasing it breaks nothing else (see below).
- **Approvals:** the approver's name is recorded in the run (a personal-data field for the owner). Free text from allowlisted visitors is the one input that can carry personal data.

## Retention
| Data | Retention period | Reason | Deletion method |
|---|---|---|---|
| Run events (including visitors' task text) for the public demo | 30 days by default (`RETENTION_DAYS`; `TODO(human) RETENTION`) | Storage limitation, Art. 5(1)(e): the demo only needs recent runs | `scripts/purge_runs.py` deletes whole runs older than the period, using a separate database role (the app role has no `DELETE`, ADR 0005). Each run is its own hash chain, so deleting it breaks no other. Task text is never written to application logs. |

## Data subject rights procedure
*Write the steps you would follow if someone asks. Include who answers, the deadline (one month under both regimes; confirm), and how you verify identity.*

| Right | Steps |
|---|---|
| Access (Art. 15) | to fill |
| Rectification (Art. 16) | to fill |
| Erasure (Art. 17) | to fill; see below |
| Objection (Art. 21), because legitimate interests is the basis | to fill |

**Erasure and the audit chain.** The audit log is hash-chained so edits are detectable. Deleting an event breaks the chain. Options in guide C11: keep personal data out of chained fields (hash a pointer), crypto-shredding, or redact before hashing. Record your choice here and in an ADR. Whether crypto-shredding counts as erasure: to verify.

**Chosen (2026-12-02, C11):** each run has its own chain starting at a fixed GENESIS value, so erasing a whole run (retention, or an Art. 17 request) deletes a complete chain and breaks no other chain. Personal data is kept out of events by design: the EDGAR tool returns parsed numbers only. The visitor's task text is the one place personal data can enter, and it is covered by run-level retention. Crypto-shredding and redact-before-hash were not needed.

## DPIA screening (Art. 35)
*A data protection impact assessment is needed for processing likely to be high risk (for example large-scale processing, profiling, special category data). Likely not mandatory here: the data is public, small in scale, and nobody is profiled. Write down why, date it, and revisit if scope changes. To confirm against the regulator's guidance (EDPB or ICO lists).*

| Screening question | Answer | Date |
|---|---|---|
| Large-scale processing of personal data? | Likely no: public company numbers, small demo traffic | to confirm |
| Special category data? | to fill | |
| Automated decisions with legal effect on people? | to fill | |

## International transfers
Prompts go to Anthropic, a US provider. Record the transfer mechanism and the provider's data processing terms: whether a data processing agreement applies, which standard contractual clauses or adequacy decision (for example the EU-US Data Privacy Framework) covers the transfer, and whether the UK addendum applies. All to verify against the provider's current terms. Also record where Postgres and the host run.

## Not legal advice
This document is a learning aid. Before running a public service that handles visitors' data, check these points with a qualified adviser or the ICO and your EU regulator's guidance.

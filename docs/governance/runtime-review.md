# Runtime security and efficiency review

| Finding | Change |
|---|---|
| Run IDs exposed allowlisted free-text traces to anonymous reads. | Require the run or admin bearer token for private runs and full trace access. Older records without visibility metadata require authentication. Send run responses with `Cache-Control: no-store`. |
| The public SSE feed exposed draft output before approval. | Send event types, IDs, timing and status in the public feed. Only the approved final report can appear in its payload. The stored audit trace is unaffected by the projection. |
| Deterministic release failures could reach the approval gate at the revision cap. Formatting tools and ungrounded calculations could count as evidence. | Reject deterministic failures at the cap and recheck the report on approval. Ground figures in SEC facts or calculations with grounded inputs. |
| UTC rollover removed in-flight spend reservations, and settling those runs could subtract newer reservations. | Carry open reservations across midnight and settle against the current day's spend. Reserve the full estimate on worker errors when a charge could be missing. |
| Exception strings and model-supplied labels could pass through the tool boundary. | Use generic errors for unexpected tool failures and escape labels in the untrusted-data wrapper. Route model calls away from providers that declare data collection. |
| The body-size check trusted the declared length. | Enforce the limit on bytes delivered to the ASGI app before JSON parsing. |
| SSE loaded the full run twice and had no connection ceiling. | Subscribe first, load history once, deduplicate by event sequence and bound simultaneous streams. |
| Calls routinely opened new connections and the EDGAR cache could stay stale or be partially written. | Reuse HTTP connections and an SEC client per API process. Coalesce SEC refreshes behind a shared throttle, expire data after six hours and replace disk files atomically. Skip later tools after a terminal tool result. |

## Dependency review

The GitHub Advisory Database matched advisories against the locked development dependency
`filelock` 4.2.10. The lockfile now uses 4.6.1, above the published patched version 4.3.0.
See [the filelock advisory](https://github.com/advisories/GHSA-22wc-j8c9-7gxg).

## Before a public launch

- The run bearer token is shared by allowlisted users, so it grants access to their shared pool
  of private runs. Use per-user identity before treating this as a multi-tenant service.
- API rate limits, stream limits and spend reservations are in-process. They reset on restart and
  are independent across replicas. Keep a provider credit limit and use an edge rate limit for a
  public service. Configure exactly the trusted number of proxy hops and prevent direct access
  to the backend when forwarded headers are enabled.
- The ZDR catalog and a live Bedrock tool call verified initial Haiku 5.5 access and pricing.
  Verify route-specific data terms and smoke-test the Google Vertex backup with the deployment
  key. Compare measured cost, latency and quality on verified tasks.
  [Routing evidence](../decisions/0008-haiku-55-default.md#live-verification)
- Provenance can establish whether a value appeared in prior evidence. Company, period and unit
  attribution still need review. Treat generated reports as untrusted text in the portfolio
  renderer and verify supplier retention terms before accepting personal information.
- GitHub reports Dependabot vulnerability alerts disabled. Enabling them requires a repository
  administrator with access to the security settings.

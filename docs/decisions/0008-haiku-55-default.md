# 0008. Set Claude Haiku 5.5 as the default

**Status** Accepted. Updates the default model in ADR 0007.

The default for every agent is `anthropic/claude-haiku-5.5`. The model adapter continues to
use OpenRouter Chat Completions. The previous Claude Haiku 4.5 identifier and rate card
remain available through `DEFAULT_MODEL`.

The OpenRouter account guardrail allows only zero data retention (ZDR) endpoints, with
OpenRouter's safety exception. The adapter also requests `provider.zdr: true` alongside
`provider.data_collection: "deny"` on every call. OpenRouter selects an eligible endpoint
for the configured model and returns an error when none is available.
[OpenRouter provider routing](https://openrouter.ai/docs/guides/routing/provider-selection)

## Routing priorities

Require ZDR first, then prefer lower cost and keep eligible routes available for failover.
The adapter leaves the provider unpinned and uses OpenRouter's default ordering and provider
fallbacks. The price-first configuration would set `provider.sort` to `"price"` and explicitly
keep `provider.allow_fallbacks` enabled. A fallback model needs verified ZDR tool support,
pricing and a matching budget rate card before use.

## Live verification

The ZDR catalog listed Amazon Bedrock and Google Vertex at $0.10 per million input tokens
and $0.50 per million output tokens at standard context lengths. The configured key and
adapter passed a live tool-call smoke test through Bedrock at a reported cost of
$0.0000781. Vertex remains a catalog-listed backup pending a key-specific smoke test.
[OpenRouter ZDR catalog](https://openrouter.ai/api/v1/endpoints/zdr)

Initial spend estimates use the Haiku 5.5 rate card. OpenRouter-reported cost takes
precedence after each call. Use a project key with a provider credit limit and compare
cost, latency and quality on verified eval tasks.

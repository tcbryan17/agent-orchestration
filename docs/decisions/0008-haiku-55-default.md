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

Initial spend estimates use the Haiku 5.5 rate card previously documented by the project.
OpenRouter-reported cost takes precedence after each call. Live model availability and routed
pricing still need verification before deployment. Use a project key with a provider credit
limit and compare cost, latency, and quality on the verified eval tasks.

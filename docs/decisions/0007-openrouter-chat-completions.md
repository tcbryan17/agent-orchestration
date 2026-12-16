# 0007. Use OpenRouter Chat Completions

**Status** Accepted for this project. Supersedes the SDK choice in ADR 0001 and
the concrete default model in ADR 0002.

## Decision

Call OpenRouter Chat Completions over the existing HTTP client through a
`MessagesClient` adapter. The adapter translates function definitions, calls,
results and finish reasons. The agent loop owns tool execution, termination and
recording. The live adapter requires `OPENROUTER_API_KEY`.

Start all agents on the OpenRouter model ID `anthropic/claude-haiku-4.5`. Keep
per-agent overrides and require a rate card for any new model. Record reported
OpenRouter cost as a decimal when available. Use the configured rate card for
pre-call estimates and when reported cost is absent.

## Alternatives

- A provider SDK would supply HTTP and response models with less adapter code. It
  would introduce a dependency and couple the internal tool and history types to that SDK.
- OpenRouter's Anthropic-compatible Messages endpoint would minimize translation for
  Claude workflows. Chat Completions provides a common request format for evaluating
  Claude alongside other tool-capable models.
- A framework could provide routing, retry policies and traces. The existing loop keeps
  those decisions visible and testable at the application layer.

## Consequences

Tool schemas request strict function arguments where configured, while the dispatcher
continues to validate calls locally. Malformed arguments return a tool error without
running the tool. Reasoning metadata is carried back to OpenRouter for multi-turn calls.
The adapter makes one HTTP attempt for a potentially billed request. The provider key's
credit limit is the spend backstop because pre-call token estimates and route rates can differ.

Re-run the eval suite before claiming comparable behavior or quality for the new model
and route. Record the routing service and selected underlying provider in the supplier
review before a public deployment.

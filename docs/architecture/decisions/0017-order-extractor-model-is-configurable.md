# ADR-0017: The order extractor's model is a setting: local Ollama or Cloudflare Workers AI

- Status: Accepted; the voice clause ("the voice worker stays on Ollama") is superseded by [ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md)
- Date: 2026-12-12

## Context and problem statement

[ADR-0009](0009-local-language-model-checked-by-code.md) chose a local model so that chat text stays at the shop. That costs the shop a computer that can run a 7B model, and a backfill makes spoken commands wait ([risks](../risks.md) R-5). A hosted model is faster on weak computers and can be larger, but the chat text then leaves the shop. The owner should choose, per installation, without a code change.

## Decision drivers

- The default must stay as private as today (Q-SEC-7).
- The code checks of ADR-0009 must protect every provider the same way (Q-INT-7).
- Align with standards, not bespoke abstractions (AGENTS.md P1): HTTP, Bearer tokens, and a documented API.
- Smallest change that is complete: Zalo intake only (AGENTS.md P2).
- Customers' message text is personal data; sending it abroad has duties under Vietnam's data protection rules ([R-8](../risks.md), [security](../quality/security.md)).

## Considered options

1. Keep Ollama only. Good: the strongest privacy, no running cost. Bad: needs a computer that can run the model, and a backfill delays spoken commands (R-5; a smaller local voice model, `VOICE_OLLAMA_MODEL`, is the other way to ease that).
2. A setting for the provider: Ollama, or Cloudflare Workers AI through its OpenAI-compatible chat completions endpoint. Good: opt-in, a published API shape, small change. Bad: two clients, and a third party for hosted shops.
3. A setting, with Cloudflare's own `/ai/run/<model>` endpoint. Good: Cloudflare's native shape. Bad: the response shape differs by model.
4. A multi-provider library (such as LiteLLM) that hides the provider. Good: many providers later. Bad: a dependency for two providers.

## Decision outcome

Option 2. `LLM_PROVIDER` is `ollama` (the default) or `cloudflare`. Both clients sit behind the existing `Llm` port, share one prompt and one answer parser, and map their errors to the same three failure kinds. All checks in code (day words, op words, numbers, validation) run after either provider, so a hosted model's answer is trusted no more than the local one.

The hosted model's name is a tuning value, not part of this decision; its accuracy, endpoint and JSON mode are confirmed by zalo-intake task 15 before an owner relies on it.

The voice worker stays on Ollama: spoken commands are the chef's words and have their own accuracy results. A shop that turns voice on still needs Ollama.

### Consequences

- Good: a shop without a strong computer can run the Assistant; the owner can compare models by changing `.env`.
- Bad: with `cloudflare`, customers' message text goes to Cloudflare, which weakens Q-SEC-7 for that installation. The owner opts in by setting the provider and a token. The Cloudflare model's accuracy is not yet measured ([risks](../risks.md) R-9).
- Bad: two clients to keep in step; the shared prompt and parser keep that small.
- Bad: the hosted shop depends on the internet and on Cloudflare: an outage or an exhausted quota holds the Zalo queue (a systemic failure, nothing lost), and the service has a cost that the local model does not.
- Duty: the owner tells customers that their messages are processed by a third party before choosing `cloudflare`.

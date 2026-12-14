# ADR-0018: One model adapter serves every use of the language model

- Status: Accepted; amended by [ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md) (a "use" is now an intent, and the runtime's model replaces the `ChatModel` port; the settings, the failure mapping and the no-fallback rule stay)
- Date: 2026-12-12

## Context and problem statement

[ADR-0017](0017-order-extractor-model-is-configurable.md) lets the owner choose between local Ollama and Cloudflare Workers AI, but only for the Zalo order extractor. The voice worker calls the Ollama client of the extractor directly (`chat_json`, [TD-2](../risks.md)), so it cannot be routed anywhere else, and a second use of the model would need a second client. The owner wants to route each use to the local or the hosted model as they like.

## Decision drivers

- One place knows how to talk to each provider: one client per provider, not one per use (AGENTS.md P3.3, single responsibility).
- A use owns its prompt, its answer parser and its code checks; it must not know which provider answers (AGENTS.md P2.2, boundary isolation).
- The code checks of [ADR-0009](0009-local-language-model-checked-by-code.md) protect every use and every provider alike (Q-INT-7).
- The default stays as private as today (Q-SEC-7).
- Resolve TD-2 instead of widening it.

## Considered options

1. Keep ADR-0017: the voice worker stays on Ollama. Good: no change. Bad: voice cannot use a hosted model; a second use would copy the Cloudflare client.
2. A shared model adapter: a small port, `ChatModel`, with one client per provider and one router that builds a client from settings. Each use gets its own settings, so Zalo and voice may use different providers. Good: no copies; any later use gets routing for free. Bad: one more module; the voice transcript, which holds a customer's name, can now leave the shop.
3. A multi-provider library (such as LiteLLM). Bad for the same reason as ADR-0017 option 4: a dependency for two providers.

## Decision outcome

Option 2.

- The port is `ChatModel.chat_json(system, user) -> object`: one request, one JSON answer. It raises the three failure kinds that exist today: unavailable (systemic), timeout (per message) and invalid (permanent).
- The Assistant gets a `shared/` package for code that more than one capability uses and none owns. Its first member is the model adapter, `shared/model_adapter/`, with `OllamaChatModel`, `CloudflareChatModel` and `create_chat_model(settings)`. It knows HTTP, status mapping and the provider's API shape, and nothing about orders.
- Each use builds its own client from its own settings: Zalo from `LLM_PROVIDER`, voice from `VOICE_LLM_PROVIDER`. Both default to `ollama`. Models and timeouts are per use; the Cloudflare account and token are shared.
- Each use keeps its prompt, `parse_answer` and checks. The `Llm` port of the extractor stays; its implementation now wraps a `ChatModel`.
- `order_extractor.llm` keeps re-exporting the exceptions under their old names as a facade, so no caller breaks. The voice worker has moved to the adapter and uses its names.
- No automatic fallback from one provider to the other, because a silent switch would send text to a third party without the owner choosing it.

ADR-0017's decision that the voice worker stays on Ollama is superseded. The rest of ADR-0017 stands: the default, the opt-in, the Cloudflare contract and the failure mapping, now implemented in the adapter.

### Consequences

- Good: routing is a setting per use; adding a use or a provider touches the adapter once.
- Good: TD-2 is resolved for the model client (zalo-intake task 12, voice-commands task 10).
- Bad: with `VOICE_LLM_PROVIDER=cloudflare` the chef's transcript, which can name a customer, goes to Cloudflare. The model still never sees the day's customer list (voice-commands V4). The owner opts in, and the notice to customers of [R-9](../risks.md) covers it.
- Bad: a hosted voice model adds an internet round trip to the 15 s voice timeout; it must be measured before use (voice-commands task 10).
- Bad: a mixed setup (Zalo hosted, voice local, or the reverse) needs both Ollama and a Cloudflare token to be right; start-up checks each use only for its own provider.

### Amendment: the runtime's model replaces the `ChatModel` port (ADR-0019 step 3, 2026-12-13)

What changed in the code, and what did not:

- **Changed.** The port is `AnswerModel.ask(intent, instructions, prompt, *, timeout)`. A "use" is an intent: its name (`zalo`, `voice`) and its answer type, a Pydantic model of the JSON object its prompt asks for. `ModelRuntime` runs each call through Pydantic AI. `create_model_runtime(settings)` builds the runtime with the Pydantic AI model of the use's provider. `OllamaChatModel`, `CloudflareChatModel` and `create_chat_model` are gone.
- **Changed.** The local provider is now called on Ollama's OpenAI-compatible endpoint (`/v1/chat/completions`), not `/api/chat`, and `think: false` is no longer sent: that endpoint cannot turn thinking off, so the local model must be one that does not think, as the default is. The hosted endpoint is the same as before.
- **Kept.** The settings and their names, the three failure kinds with the same mapping and reasons per provider, and no fallback from one provider to the other.
- **Kept.** Each use's prompt, `parse_answer` and checks, the extractor's `Llm` port and its facade names. The model still never sees the day's customers.

How each call is asked (prompted answers, one request, no tools, no output retries), and why: [order-intake design](../../specs/order-intake/2.design.md#model-runtime) and [LLM routing](../llm-routing.md).

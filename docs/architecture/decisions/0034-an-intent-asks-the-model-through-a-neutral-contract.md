# ADR-0034: An intent asks the model through a provider-neutral contract

- Status: Accepted
- Date: 2026-12-20
- Amends: [ADR-0018](0018-one-model-adapter-for-every-use-of-the-model.md) (a use no longer holds its model client; the port takes one request), [ADR-0020](0020-one-name-per-idea-and-one-job-per-module-in-the-assistant.md) (`ModelQuery` is removed, and `ModelRequest` is the contract's)

## Context and problem statement

An intent only decides, and the worker acts ([ADR-0019](0019-order-assistant-reads-an-internal-message-queue.md)). For the model this was not so. Each intent was built with a running model client, the model was called through `intent.model`, and the request it returned held a type of the model adapter. So the rules of a channel depended on the code that calls a provider, and a request could not be written down without it.

What should stand between an intent and a model, so that an intent knows neither the model nor the provider?

## Decision drivers

- **Boundary isolation** (AGENTS.md P2.2): an intent depends on data, not on an adapter or a library.
- **Standards first** (AGENTS.md P1): known names and shapes, not our own inventions.
- **Any provider can carry it**: OpenAI, Anthropic, Gemini and the two routes in use.
- **No change in what the model is asked**: accuracy was measured on today's requests (order-intake 4.2, 4.7).

## Considered options

| Option | Deciding reason |
|---|---|
| 1. Keep the adapter's `ModelQuery`, and an intent that holds a model | The problem itself |
| 2. Pydantic AI's message types as the contract | Every intent depends on one library's version ([R-10](../risks.md)) |
| 3. OpenAI's Chat Completions format | OpenAI recommends its successor for new work, and it has no tool calls on some of its newest models |
| 4. All of Open Responses | Holds settings that some providers refuse, such as `temperature` and a forced tool call |
| **5. A small subset of Open Responses, as our own types** | **Chosen**: standard names, no dependency, and only what every provider honours |

The fields, the mapping to each provider and the citations: [model contract](../../specs/order-assistant/2.design-model-contract.md).

## Decision outcome

Option 5.

- **The contract is plain data** in `contracts/model.py`: `ModelRequest` and `ModelResponse`, with the three model errors of ADR-0018. It imports no provider, library or HTTP client.
- **An intent holds no model.** It returns a `ModelRequest` and reads a `ModelResponse`.
- **The worker asks.** It is given one `AnswerModel` per intent, by name, and an intent without one stops the start.
- **The adapter translates**, and alone decides what is not the intent's business: model, timeout, `temperature`, output limit, and that a provider never stores the text.
- **The intent owns any loop.** One request gets one response. If an intent later needs a tool, it decides whether to ask again and when to stop. The worker makes the calls.
- **No tool types yet.** They come with the first intent that passes ADR-0019's [gates for tools](0019-order-assistant-reads-an-internal-message-queue.md#gates-for-tools).

The rest of ADR-0018 stands: one adapter, a route per use, the failure mapping, and no fallback to another provider.

## Consequences

- Good: an intent is tested with plain data, and a test refuses any import of the model adapter outside its settings file.
- Good: a new provider changes the adapter only.
- Good: the requests sent are the same as before, byte for byte, on both routes.
- Bad: one more translation to keep, from the contract to Pydantic AI.
- Bad: a provider's special feature, such as caching marks, cannot be reached from an intent until the contract has a field for it.
- Bad: each intent's package still loads the adapter, because its `config.py` holds the owner's model settings. Moving them out is a separate change.

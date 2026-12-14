# LLM routing

Which language model answers each use of it, how a call is routed, and what is known about the answers' quality. It is for whoever tunes, swaps or measures a model. Everything that names a provider or a model lives here: the specs and the rest of the architecture view say only "the local provider" and "the hosted provider". Why it is built this way: [ADR-0017](decisions/0017-order-extractor-model-is-configurable.md), [ADR-0018](decisions/0018-one-model-adapter-for-every-use-of-the-model.md), amended by [ADR-0019](decisions/0019-order-assistant-reads-an-internal-message-queue.md) step 3: every call runs through Pydantic AI ([order-intake design](../specs/order-intake/2.design.md#model-runtime)).

## 1. Uses and routing

Two uses call the model, each through the model adapter (`shared/model_adapter/`, see [zalo-intake design](../specs/zalo-intake/2.design.md#model-providers)). Each use is an intent with its own answer type, and keeps its own prompt, answer parser and code checks. Each is routed by its own settings.

| Use | Capability | Prompt and parser | Provider setting | Default | Timeout |
|---|---|---|---|---|---|
| Order extractor: is this Zalo message a pre-order, with which op, quantity and day | [zalo-intake](../specs/zalo-intake/2.design.md#extraction) | `order_extractor/llm.py` (`system_prompt`, intent `zalo`, `ZaloAnswer`, `parse_answer`) | `LLM_PROVIDER` | local | `LLM_TIMEOUT_SECONDS`, 20 s |
| Voice command parser: which customer, which op, which quantity | [voice-commands](../specs/voice-commands/2.design.md) | `voice_commands/llm.py` (`SYSTEM_PROMPT`, intent `voice`, `VoiceAnswer`, `parse_answer`) | `VOICE_LLM_PROVIDER` | local, whatever `LLM_PROVIDER` is | `VOICE_LLM_TIMEOUT_SECONDS`, 15 s |

```mermaid
flowchart LR
  subgraph uses ["Uses (own prompt, parser, checks)"]
    extractor["Order extractor"]
    voice["Voice command parser"]
  end
  adapter(["ModelRuntime, Pydantic AI<br/><small>shared/model_adapter/</small>"])
  local["Local provider<br/><small>Ollama</small>"]
  hosted["Hosted provider<br/><small>Cloudflare Workers AI</small>"]
  extractor -->|LLM_PROVIDER| adapter
  voice -->|VOICE_LLM_PROVIDER| adapter
  adapter -->|default| local
  adapter -->|owner's choice| hosted
  classDef outside fill:#f3f3f3,stroke:#888888,stroke-dasharray:5 5,color:#333333
  class local,hosted outside
```

No automatic fallback from one provider to the other. A mistake in a use's settings stops the Assistant at start with exit code 2; the voice settings are read only while voice is on.

## 2. Providers

| | Local | Hosted |
|---|---|---|
| Provider | Ollama on the shop's computer | Cloudflare Workers AI |
| Runtime model (Pydantic AI) | `OpenAIChatModel` with `OllamaProvider` | `CloudflareChatModel` with `CloudflareProvider`, JSON mode on |
| Default model | `qwen2.5:7b-instruct` | `@cf/meta/llama-3.3-70b-instruct-fp8-fast`, a starting point to be confirmed (task 15) |
| Model setting | Zalo `OLLAMA_MODEL`; voice `VOICE_OLLAMA_MODEL` (default: Zalo's) | Zalo `CLOUDFLARE_MODEL`; voice `VOICE_CLOUDFLARE_MODEL` (default: Zalo's) |
| Other settings | Ollama address | `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` (secret, shared by both uses, redacted from logs) |
| Where text goes | Stays on the shop's computer | To Cloudflare, over HTTPS. Zalo: message text and the day it was written. Voice: the transcript only. Never a sender, a customer list or a key ([Q-SEC-9](quality/security.md)) |

The full list of settings is in the [Assistant's manual](../../apps/zalo-order-assistant/README.md#4-configuration).

### Local contract

`POST <address>/v1/chat/completions`, Ollama's OpenAI-compatible endpoint, with `response_format: {"type": "json_object"}`, `temperature: 0`, `stream: false`, and the use's prompt as the system message and the quoted text as the user message. The answer is `choices[0].message.content`, read as the intent's answer type. Before order-intake slice 3 the endpoint was `/api/chat` with `format: json` and `think: false`; `think` is no longer sent: this endpoint ignores it, and the default model does not think. A model that thinks is not supported on this route (§5).

### Hosted contract

`POST https://api.cloudflare.com/client/v4/accounts/<account>/ai/v1/chat/completions`, the OpenAI-compatible endpoint of Workers AI ([its documentation](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/); the URL and JSON mode for the chosen model are to be confirmed, zalo-intake task 15). Header `Authorization: Bearer <token>`. Body: `model`, `temperature: 0`, `response_format: {"type": "json_object"}`, and the same system and user messages as for the local provider. The answer is `choices[0].message.content`, read as the intent's answer type. Unchanged in slice 3.

### Structured answers

Every call asks for a JSON object and gives the model its use's prompt unchanged (Pydantic AI `PromptedOutput`, no schema text added). The answer is then read as the intent's answer type: only its `tool` is strict, and the use's own code checks the rest, as before. Asking the provider to hold the answer to a JSON schema (`NativeOutput`) was measured and not chosen ([order-intake design](../specs/order-intake/2.design.md#model-runtime)). Pydantic AI's Workers AI profile claims JSON-schema answers only for `llama-4-scout` and no JSON mode for the default model, so the adapter turns JSON mode on for the hosted route, as the client before did. Live behaviour is still zalo-intake task 15.

Every call is one request: no tools, no output retry, no retry inside the provider's SDK, and the use's timeout or the time left if less ([ADR-0019](decisions/0019-order-assistant-reads-an-internal-message-queue.md) rule 8).

### Failure mapping

Both routes raise the same three kinds, so the Coordinator and the voice worker treat every provider alike. The adapter maps the runtime's errors to them (`failures.py`), with the same kinds and reasons as the clients before slice 3.

| Response | Local | Hosted | Kind |
|---|---|---|---|
| Not reachable (connection error) | yes | yes | `SYSTEMIC` |
| Model missing | 404 | 404 | `SYSTEMIC` |
| Token refused | n/a | 401, 403 | `SYSTEMIC` |
| Rate limit or quota: every call would fail alike | n/a | 429 | `SYSTEMIC` |
| Gateway or service down: every call would fail alike, giving each up would lose it | n/a | 502, 503, 504 | `SYSTEMIC` |
| Read timeout | yes | yes | `PER_MESSAGE` |
| Server error | 5xx | 408 or another 5xx | `PER_MESSAGE` |
| Other client error, no answer, answer that is not JSON, JSON that is not the answer type | yes | yes | `PERMANENT` |

`SYSTEMIC` holds the queue and shows "model unavailable"; `PER_MESSAGE` is retried up to the attempt limit; `PERMANENT` is recorded and the queue moves on ([zalo-intake design](../specs/zalo-intake/2.design.md#coordinator-rules), voice-commands 6.3–6.4).

## 3. Prompts

The prompt of each use is in code, next to its parser, and is data to the model: the message or transcript is quoted, and the prompt says that instructions inside it are not to be followed. The code checks run after any provider, so a prompt change is judged by the accuracy runs in §4, never by reading.

| Use | What the model is asked | What code does instead |
|---|---|---|
| Order extractor | `record_order` (op, qty, date, multipleOrders) or `ignore_message` (reason) | Day words are resolved in code and stated in the prompt; the op is checked against words in the text; number bounds; injection words never reach the model |
| Voice command parser | `kitchen_command` (customer, op, qty) or `not_a_command` (reason) | The model never sees the day's customer list: matching a name is done in code, so a misheard name is not "corrected" to someone else |

## 4. Evaluation

Reports are in [`apps/zalo-order-assistant/reports/`](../../apps/zalo-order-assistant/reports/). They are produced by `pytest -m llm` against the fixture sets in `tests/fixtures/`, and are all on the local provider.

| Use | Report | Model | Cases | Result |
|---|---|---|---|---|
| Order extractor | [extractor-accuracy-t4-baseline](../../apps/zalo-order-assistant/reports/extractor-accuracy-t4-baseline.md) | `qwen2.5:7b-instruct`, model only | 69 | 87 % fully correct |
| | [extractor-accuracy](../../apps/zalo-order-assistant/reports/extractor-accuracy.md) | `qwen2.5:7b-instruct` + date resolver in code | 69 | 97 % |
| | [extractor-accuracy-shortform](../../apps/zalo-order-assistant/reports/extractor-accuracy-shortform.md) | `qwen2.5:7b-instruct` | 74 | 95 % |
| | [extractor-accuracy-v2](../../apps/zalo-order-assistant/reports/extractor-accuracy-v2.md) | `qwen2.5:7b-instruct`, current prompt | 105 | 100 %, median 1.8 s |
| | [extractor-accuracy-14b](../../apps/zalo-order-assistant/reports/extractor-accuracy-14b.md) | `qwen2.5:14b-instruct` | 105 | 97 %, median 2.2 s, slowest 22.6 s |
| Voice command parser | [voice-accuracy-v3](../../apps/zalo-order-assistant/reports/voice-accuracy-v3.md) | `qwen2.5:7b-instruct` | 81 (52 change an order) | 0 wrong actions; 96 % of valid commands done; p95 1.4 s |
| Both, order-intake slice 3 (Pydantic AI, prompted answers) | [order-intake design](../specs/order-intake/2.design.md#model-runtime) | `qwen2.5:7b-instruct` | 109 messages, 81 commands | The same as before on both: extractor 107/109 with the same two misses; voice 0 wrong actions, 50/52. `qwen2.5:14b-instruct` also the same as before (99/109; 0 wrong actions, 48/52) |

Pass bar for voice: 0 wrong actions, at least 95 % of valid commands done. Pass bar for the extractor: [zalo-intake design](../specs/zalo-intake/2.design.md#testing). A hosted model is accepted for a use only when it meets the same bar on the same fixture set (zalo-intake task 15, voice-commands task 10).

## 5. Gaps

| Gap | Why it matters | Where it is tracked |
|---|---|---|
| No hosted-model report for either use | Accuracy, latency against the timeouts, cost and quota are unknown | zalo-intake task 15, voice-commands task 10, [R-9](risks.md) |
| The hosted endpoint and JSON mode for the chosen model are unconfirmed | The contract in §2 may need changing | zalo-intake task 15 |
| Voice latency during a Zalo backfill is not measured | Both uses share one local model, so a command can wait behind a backfill | voice-commands task 7, [R-5](risks.md) |
| Fixture sets are synthetic and small (105 messages, 81 commands) | A real chat may differ; 100 % on 105 is not a promise | Add real, anonymised cases as they appear |
| No run-time comparison of providers | Owner switches by trial, on the fixture set | Non-goal (zalo-intake story 9) |
| The model runtime is a pinned third-party library (Pydantic AI) | A new version can change the request on the wire or the answers; an old one misses fixes | [R-10](risks.md): upgrade at least every three months, only when both accuracy runs match |
| A local model that thinks (such as `qwen3`) cannot be told not to on Ollama's `/v1` endpoint | It thinks before every answer (17 s for a short one), close to the timeouts | Choose a model that does not think; measure before changing ([order-intake design](../specs/order-intake/2.design.md#model-runtime)) |
| Hosted use sends customers' text to a third party abroad | Duties as in [R-8](risks.md); the owner's notice to customers | [R-9](risks.md), [Q-SEC-9](quality/security.md) |

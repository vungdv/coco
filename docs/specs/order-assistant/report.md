# How each provider takes a model request

This is a reference for whoever reads or changes the [model adapter](apps/assistant/src/assistant/shared/model_adapter/), the code that sends our questions to a language model. It compares the request we send today with what OpenAI, Anthropic and Gemini expect, and explains the ways to ask for a JSON answer.

It describes the providers as of **2026-12-20**. These interfaces change often, so check the linked page before you build on a detail. Marks such as [[A1]](#anthropic) point to the sources at the end. Our own contract and the reasons for it are in the [model contract](docs/specs/order-assistant/2.design-model-contract.md); if the two docs differ, that one decides.

## 1. The short answer

- **Our request is not in a Qwen format.** It is in OpenAI's Chat Completions format. Ollama, which runs Qwen on the shop's computer, copies that format [[L1]](#ollama-and-cloudflare), and so does our hosted route, Cloudflare Workers AI.
- **All providers take the same three things**: instructions, a conversation, and an answer format. Only the names and places differ.
- **We ask for JSON in two places.** `response_format` makes the answer valid JSON. The prompt says which fields to write. Without the prompt, the model makes up its own fields ([section 5.2](#52-what-each-way-does-on-our-local-model)).
- **A schema is the stronger way.** With it, the provider holds the answer to the exact fields. All of them offer one, and Anthropic offers nothing weaker.
- **A schema holds the shape, never the facts.** Our code must still check what the answer says.
- **Three settings do not carry over**: `temperature`, turning thinking off, and the limit on the answer's length ([section 6](#6-settings-that-do-not-carry-over)).
- **Some providers keep our customers' messages** unless each request says not to ([section 7](#7-what-the-provider-keeps)).

## 2. What happens to the list of messages

A model does not read a list of messages. It reads one long text and continues it. This diagram shows where the list becomes that text. The blue box is the part that differs per provider, and that this doc compares.

```mermaid
flowchart LR
  subgraph repo ["Built in this repo"]
    intent["Intent<br/><small>ModelRequest</small>"]
    adapter["Model adapter<br/><small>shared/model_adapter/</small>"]
  end

  subgraph wireBox ["On the network"]
    body["JSON request body,<br/>in the provider's format"]
  end

  subgraph serverBox ["At the provider"]
    template["Writes the messages<br/>as one text"]
    model["Model"]
    limit["Limits each next word<br/>to valid JSON or a schema"]
  end

  intent --> adapter
  adapter --> body
  body -->|instructions, messages| template
  body -->|answer format| limit
  template --> model
  limit --> model

  classDef key fill:#1d4ed8,stroke:#93c5fd,stroke-width:4px,color:#ffffff
  class body key
```

For Qwen we can see that text, because Ollama keeps the template with the model (`ollama show qwen2.5:7b-instruct --template`):

```text
<|im_start|>system
You read ONE chat message ...<|im_end|>
<|im_start|>user
MESSAGE (data): ...<|im_end|>
<|im_start|>assistant
```

The model writes its answer after the last line. This is the only part that belongs to Qwen, and Ollama writes it for us. Hosted providers do the same step out of sight.

The answer format usually takes the other path in the diagram: it is not part of the text, but a limit on what the model may write next. Anthropic does both: it also adds a system prompt of its own that explains the format, which costs some input tokens [[A2]](#anthropic).

## 3. The request, side by side

OpenAI and Google each have two interfaces. Both recommend the newer one for new work and still support the older one [[O1]](#openai) [[G1]](#gemini).

### 3.1 Address and key

| Interface | Address | Headers |
|---|---|---|
| Ollama (Chat Completions) | `POST http://localhost:11434/v1/chat/completions` | None needed |
| OpenAI Chat Completions, older | `POST https://api.openai.com/v1/chat/completions` | `Authorization: Bearer <key>` |
| OpenAI Responses, newer | `POST https://api.openai.com/v1/responses` | `Authorization: Bearer <key>` |
| Anthropic Messages | `POST https://api.anthropic.com/v1/messages` | `x-api-key: <key>`, `anthropic-version: 2026-10-21` |
| Gemini `generateContent`, older | `POST https://generativelanguage.googleapis.com/v1beta/models/<model>:generateContent` | `x-goog-api-key: <key>` |
| Gemini Interactions, newer | `POST https://generativelanguage.googleapis.com/v1beta/interactions` | `x-goog-api-key: <key>` |

### 3.2 Fields

| What | Chat Completions (ours today) | OpenAI Responses | Anthropic Messages | Gemini `generateContent` | Gemini Interactions |
|---|---|---|---|---|---|
| Model name | `model` | `model` | `model` | In the address | `model` |
| Instructions | First item of `messages`, role `system` | `instructions` | `system` | `systemInstruction.parts[]` | `system_instruction` |
| Conversation | `messages[]` | `input`: text or a list | `messages[]` | `contents[].parts[]` | `input`: text or a list |
| Who speaks | `user`, `assistant` | `user`, `assistant` | `user`, `assistant` | `user`, `model` | `user_input`, `model_output` |
| JSON, no schema | `response_format`: `json_object` | `text.format`: `json_object` | Not offered | `generationConfig.responseMimeType` | `response_format.mime_type` |
| JSON with a schema | `response_format`: `json_schema` | `text.format`: `json_schema` | `output_config.format`: `json_schema` | Add `generationConfig.responseJsonSchema` | Add `response_format.schema` |
| Thinking | `reasoning_effort` | `reasoning.effort` | `output_config.effort` | `generationConfig.thinkingConfig.thinkingLevel` | `generation_config.thinking_level` |
| Limit on the answer | `max_completion_tokens` | `max_output_tokens` | `max_tokens`, **required** | `generationConfig.maxOutputTokens` | `generation_config.max_output_tokens` |

On OpenAI's own reasoning models, the role `developer` replaces `system` in Chat Completions [[O2]](#openai).

### 3.3 The same question in each format

Each body asks the same thing with a schema. The model names are examples, not a choice. `"schema": {}` stands for the schema in [section 5.3](#53-one-schema-that-works-everywhere), and the prompts are shortened.

**Ollama, as we send it today** (no schema):

```json
{
  "model": "qwen2.5:7b-instruct",
  "messages": [
    {"role": "system", "content": "You read ONE chat message ... Reply with ONLY one JSON object ..."},
    {"role": "user", "content": "MESSAGE (data):\n<<<\nCho em đặt 2 suất\n>>>"}
  ],
  "response_format": {"type": "json_object"},
  "temperature": 0,
  "reasoning_effort": "none",
  "stream": false
}
```

**Ollama with a schema.** Only `response_format` changes:

```json
{
  "response_format": {
    "type": "json_schema",
    "json_schema": {"name": "zalo", "strict": true, "schema": {}}
  }
}
```

**OpenAI Responses.** The format has one level less than in Chat Completions: `name`, `strict` and `schema` sit beside `type`.

```json
{
  "model": "gpt-6.1-sol",
  "instructions": "You read ONE chat message ...",
  "input": [{"role": "user", "content": "MESSAGE (data):\n<<<\nCho em đặt 2 suất\n>>>"}],
  "text": {"format": {"type": "json_schema", "name": "zalo", "strict": true, "schema": {}}},
  "reasoning": {"effort": "low"},
  "store": false
}
```

**Anthropic Messages.** There is no `name` and no `strict`: a schema is always enforced.

```json
{
  "model": "claude-opus-5-5",
  "max_tokens": 16000,
  "system": "You read ONE chat message ...",
  "messages": [{"role": "user", "content": "MESSAGE (data):\n<<<\nCho em đặt 2 suất\n>>>"}],
  "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": {}}}
}
```

**Gemini Interactions:**

```json
{
  "model": "gemini-3.8-flash",
  "system_instruction": "You read ONE chat message ...",
  "input": [
    {"type": "user_input", "content": [{"type": "text", "text": "MESSAGE (data):\n<<<\nCho em đặt 2 suất\n>>>"}]}
  ],
  "response_format": {"type": "text", "mime_type": "application/json", "schema": {}},
  "generation_config": {"thinking_level": "low"},
  "store": false
}
```

**Gemini `generateContent`:**

```json
{
  "systemInstruction": {"parts": [{"text": "You read ONE chat message ..."}]},
  "contents": [{"role": "user", "parts": [{"text": "MESSAGE (data):\n<<<\nCho em đặt 2 suất\n>>>"}]}],
  "generationConfig": {
    "responseMimeType": "application/json",
    "responseJsonSchema": {},
    "thinkingConfig": {"thinkingLevel": "low"}
  }
}
```

## 4. Reading the answer

In every format the JSON comes back **as text inside a string**, so our code has to parse it. The place and the end signal differ:

| | Chat Completions | OpenAI Responses | Anthropic | Gemini `generateContent` | Gemini Interactions |
|---|---|---|---|---|---|
| Where the text is | `choices[0].message.content` | `output[]`: the `message` item, then its `output_text` part | `content[]`: the `text` block | `candidates[0].content.parts[0].text` | `steps[]`: the `model_output` step |
| Finished well | `finish_reason`: `stop` | `status`: `completed` | `stop_reason`: `end_turn` | `finishReason`: `STOP` | `status`: `completed` |
| Cut off at the limit | `length` | `incomplete`, reason `max_output_tokens` | `max_tokens` or `model_context_window_exceeded` | `MAX_TOKENS` | `incomplete` |
| Refused or filtered | `content_filter`, or text in `message.refusal` | A `refusal` part, or reason `content_filter` | `refusal` | `SAFETY` and others | An error such as `safety` |

Two traps:

- **Do not take the first item of a list.** OpenAI Responses, Anthropic and Gemini Interactions can put the model's thinking before the answer. Look for the item by its type.
- **A refusal can be an HTTP 200.** Anthropic says so outright [[A3]](#anthropic). With a schema, a refused or cut-off answer may not match it, so check the end signal before you parse [[A2]](#anthropic).

## 5. Asking for a JSON answer

### 5.1 The three ways

| Way | What the provider holds the answer to | Who offers it |
|---|---|---|
| **Prompt only** | Nothing | Everyone |
| **JSON mode** | Valid JSON, with any fields | Ollama, Workers AI, OpenAI, Gemini. Not Anthropic |
| **Schema** | The fields, types and fixed values you list | Everyone; on Workers AI it may fail (below) |

We use JSON mode plus a description in the prompt. In the code this is `PromptedOutput`. The schema is `NativeOutput`, used when a request's format has `strict=True` ([`runtime.py`](apps/assistant/src/assistant/shared/model_adapter/runtime.py)).

Keep the description in the prompt, whichever way you choose:

- OpenAI's JSON mode returns an error when the word "JSON" is nowhere in the conversation [[O3]](#openai).
- Ollama advises putting the schema in the prompt as well [[L2]](#ollama-and-cloudflare).
- The description also carries meaning that a schema cannot, such as when an order is `set` and not `add`.

Provider differences with a schema:

- **OpenAI** recommends a schema over JSON mode whenever possible [[O3]](#openai).
- **Anthropic** is slower on the first request with a new schema, then keeps the prepared schema for 24 hours after its last use [[A2]](#anthropic). Never put personal data in a schema.
- **Workers AI** does not guarantee the schema. It can return the error "JSON Mode couldn't be met", which the caller must handle [[C1]](#ollama-and-cloudflare).
- **Ollama** supports a schema on the local computer, but its cloud service does not [[L2]](#ollama-and-cloudflare).

### 5.2 What each way does on our local model

We sent two invented messages to `qwen2.5:7b-instruct` (Ollama 0.40.5) on 2026-12-20. "Our prompt" is the real Zalo prompt. "Short prompt" only asks whether the message is a pre-order, and names no fields. With JSON mode it also says "Answer in JSON".

The answers to "Cho em đặt 2 suất ạ" ("I'd like to order 2 portions"):

| Prompt | Format | Answer |
|---|---|---|
| Ours | None | `{"tool": "record_order", "op": "add", "qty": 2, "date": "2026-12-21", "multipleOrders": false}` |
| Ours | JSON mode (today) | The same |
| Ours | Schema | The same, plus `"reason": null` |
| Short | JSON mode | `{"isPreOrder": true, "productCategory": "home kitchen", "quantity": 2}` |
| Short | Schema | `{"tool": "record_order", "op": "add", "qty": 2, "date": null, "multipleOrders": false, "reason": "chat"}` |

The answers to "Cơm ngon quá cả nhà ơi" ("The food is so good, everyone"):

| Prompt | Format | Answer |
|---|---|---|
| Ours | None, or JSON mode | `{"tool": "ignore_message", "reason": "thanks"}` |
| Ours | Schema | The same, with the other fields `null` |
| Short | JSON mode | `{"isPreOrder": false}` |
| Short | Schema | `{"tool": "record_order", "op": "note", "qty": 0, "date": "", ...}`: the right shape, the wrong answer |

What this shows:

- **The prompt gives the fields and the meaning.** JSON mode alone gave fields that our code does not know.
- **The schema gives the shape only.** With a poor prompt, it made a compliment look like an order.
- **Good shape can hold a wrong fact.** With our full prompt, the model gave a date that the customer never named, although the prompt says "Never invent a date". It does no harm, because our code works out the day itself and only logs the model's ([`checks.py`](apps/assistant/src/assistant/order_assistant/preorder/checks.py)).
- **Ollama does not add the schema to the prompt.** The prompt was 1,345 tokens with and without it.

Two messages explain the mechanism; they do not measure quality. On the full set of 109 Zalo messages, on 2026-12-13, this model got 107 right with JSON mode and 108 with a schema ([order-intake design](docs/specs/order-intake/2.design.md#model-runtime)). We kept JSON mode then, because that change was not allowed to alter any answer.

### 5.3 One schema that works everywhere

Each provider supports a different part of JSON Schema. A schema that follows these rules fits them all:

1. The root is one object, not a choice (`anyOf`) between two.
2. Every object lists **all** its fields in `required` and sets `additionalProperties: false`.
3. A field that may be empty is still required, and may be `null`.
4. It uses no `oneOf`, `allOf` or `not`, no recursion, and no limits on numbers or text length. Our code checks those.

The Zalo answer, written that way:

```json
{
  "type": "object",
  "properties": {
    "tool": {"type": "string", "enum": ["record_order", "ignore_message"]},
    "op": {"anyOf": [{"type": "string", "enum": ["add", "reduce", "set", "cancel", "note"]}, {"type": "null"}]},
    "qty": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
    "date": {"anyOf": [{"type": "string", "description": "YYYY-MM-DD"}, {"type": "null"}]},
    "multipleOrders": {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
    "reason": {
      "anyOf": [
        {"type": "string", "enum": ["chat", "question", "receipt", "thanks", "past", "several", "other"]},
        {"type": "null"}
      ]
    }
  },
  "required": ["tool", "op", "qty", "date", "multipleOrders", "reason"],
  "additionalProperties": false
}
```

Our schema today, `PreorderAnswer` in [`prompt.py`](apps/assistant/src/assistant/order_assistant/preorder/prompt.py), is already one object. It breaks rule 2, because it allows extra fields and requires only `tool`. The prompt would change too: it now says to leave `date` out when no day is named, not to write `null`. Both changes can alter answers, so they need an accuracy run first.

What happens when a schema breaks the rules:

| Provider | What happens |
|---|---|
| OpenAI | An error, for a root `anyOf`, a field missing from `required`, or `allOf` and `not` [[O3]](#openai) |
| Anthropic | A 400, for `oneOf`, `not`, recursion, and number or text limits. Also at most 24 optional fields and 16 fields with a choice of types; the schema above has 5 [[A4]](#anthropic) |
| Gemini | Often **nothing**: it ignores `allOf` and text limits, and treats `oneOf` as `anyOf` [[G2]](#gemini). A schema that is too complex gets a 400 |

## 6. Settings that do not carry over

| Setting we send today | OpenAI | Anthropic | Gemini |
|---|---|---|---|
| `temperature: 0`, for steady answers | A reasoning model can answer 400 [[O4]](#openai) | **400 on every model** from version `2026-10-21` [[A5]](#anthropic) | Ignored without a warning by newer models [[G3]](#gemini) |
| `reasoning_effort: "none"`, to turn thinking off | Depends on the model. Several newer ones answer 400 to `none`; the default is `medium` [[O4]](#openai) | Claude Opus 5.5 cannot turn it off; lower `output_config.effort` to `low` [[A5]](#anthropic) | No off switch in the guide; some models have `minimal`, "near-off" [[G4]](#gemini) |
| No limit on the answer's length | Optional | `max_tokens` is required [[A1]](#anthropic) | Optional |

On all three, the limit counts the model's thinking as well as its answer. A limit that looks generous for a short JSON object can still cut it off.

Without `temperature: 0`, the same message may not always get the same answer. An accuracy run on such a provider should be repeated, not run once.

## 7. What the provider keeps

A customer's message is personal data, so this decides whether we may use a provider at all ([Q-SEC-9](docs/architecture/quality/security.md)).

| Interface | Kept by default? | What to send |
|---|---|---|
| Ollama on the shop's computer | The message never leaves the shop | Nothing |
| OpenAI Responses | **Yes**, for at least 30 days [[O1]](#openai) | `store: false` |
| OpenAI Chat Completions | Depends on the project's logging setting; off for new organisations [[O2]](#openai) | `store: false` |
| Gemini Interactions | **Yes**: 55 days when paid, 1 day when free [[G5]](#gemini) | `store: false` |
| Gemini `generateContent` | Depends on the project's logging setting [[G6]](#gemini) | `store: false` |
| Anthropic Messages | The request has no `store` field | Nothing to send; the account's terms decide |

`store: false` covers only this storage. A provider may keep data for other reasons, such as finding abuse. We did not compare those terms, so read them before sending a real message.

## 8. Errors

The same HTTP status can need a different reaction per provider. Today's rules are in [LLM routing](docs/architecture/llm-routing.md#failure-mapping). These Anthropic cases are the ones most likely to surprise us:

| Status | Meaning | Why it matters |
|---|---|---|
| 400 | A bad request, **or a spend limit was reached** [[A6]](#anthropic) | Read as a bad request, it would drop every order until someone raises the limit |
| 402 | A billing problem [[A6]](#anthropic) | Every call fails alike, so the queue should wait |
| 529 | The service is overloaded [[A6]](#anthropic) | Not in the usual list of codes to wait on |

## 9. What a new provider needs in this repo

Intents do not change. They build a `ModelRequest` ([`contracts/model.py`](apps/assistant/src/assistant/contracts/model.py)) and know no provider. The work is in the adapter:

1. Add the provider to [`settings.py`](apps/assistant/src/assistant/shared/model_adapter/settings.py), with its key, and to [`providers.py`](apps/assistant/src/assistant/shared/model_adapter/providers.py).
2. Stop sending `temperature` to it, now set for every provider in [`runtime.py`](apps/assistant/src/assistant/shared/model_adapter/runtime.py).
3. Send `store: false` where [section 7](#7-what-the-provider-keeps) says so, and test that it is on the wire.
4. For Anthropic, add a setting for `max_tokens`, and choose between prompt only and a schema.
5. Set the thinking level, and check that an answer arrives within the time limit.
6. Map its errors in [`error_map.py`](apps/assistant/src/assistant/shared/model_adapter/error_map.py), and add its check to [`check.py`](apps/assistant/src/assistant/shared/model_adapter/check.py).
7. Run both accuracy sets ([LLM routing](docs/architecture/llm-routing.md#4-evaluation)) before a real message goes there.

**A lead for the hosted route.** Cloudflare's page lists our default hosted model, `llama-3.3-70b-instruct-fp8-fast`, as able to follow a schema [[C1]](#ollama-and-cloudflare). Our docs say that Pydantic AI, the library we call it through, does not claim this for that model. So the library may be what holds us back, not the provider. Test it with [preorder task 15](docs/specs/preorder/3.tasks.md).

## 10. What was checked, and what was not

| Claim | How it was checked on 2026-12-20 |
|---|---|
| Bodies for Chat Completions and OpenAI Responses | Valid against OpenAI's published OpenAPI file |
| Body for Anthropic | Valid against the types of the official Python SDK, 2.23.0 |
| Body for Gemini Interactions | Valid against Google's OpenAPI file. `response_format` was checked on its own, because the file's rule for that field rejects every text format |
| Body for Gemini `generateContent` | Field names only, against Google's discovery file |
| Local answers in section 5.2 | Run on the local model, once each |
| The diagram in section 2 | Its syntax was checked with Mermaid |
| Everything else | Read in the providers' docs or their published schema files |

**Not checked:**

- No request was sent to OpenAI, Anthropic, Gemini or Cloudflare.
- For part of OpenAI's schema and reasoning pages we had a summary, not the full text. The summaries disagreed on whether OpenAI accepts limits on text length, so rule 4 in [section 5.3](#53-one-schema-that-works-everywhere) avoids them.

**Not covered:** tools, streaming, images, prompt caching, price and speed. Tools are in the [model contract](docs/specs/order-assistant/2.design-model-contract.md).

## References

All read on 2026-12-20.

### OpenAI

- **O1** [Migrate to the Responses API](https://developers.openai.com/api/docs/guides/migrate-to-responses)
- **O2** [Create a chat completion](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)
- **O3** [Structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs)
- **O4** [Reasoning models](https://developers.openai.com/api/docs/guides/reasoning)

### Anthropic

- **A1** [Create a message](https://platform.claude.com/docs/en/api/messages/create)
- **A2** [Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- **A3** [Handling stop reasons](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons)
- **A4** [Schema rules for structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs/schema-rules)
- **A5** [Claude Opus 5.5 migration guide](https://platform.claude.com/docs/en/models/opus-5-5/migration-guide). The rule for version `2026-10-21` is from the Claude API reference bundled with Claude Code.
- **A6** [Errors](https://platform.claude.com/docs/en/api/errors)

### Gemini

- **G1** [Migrate to the Interactions API](https://aistudio.google.com/docs/migrate-to-interactions)
- **G2** [Structured outputs](https://aistudio.google.com/docs/structured-output)
- **G3** [Troubleshooting](https://aistudio.google.com/docs/troubleshooting)
- **G4** [Thinking](https://aistudio.google.com/docs/thinking)
- **G5** [Interactions overview](https://aistudio.google.com/docs/interactions-overview)
- **G6** [Discovery file of `generateContent`](https://generativelanguage.googleapis.com/$discovery/rest?version=v1beta), revision 20261219, field `store`

### Ollama and Cloudflare

- **L1** [Ollama: OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- **L2** [Ollama: structured outputs](https://docs.ollama.com/capabilities/structured-outputs)
- **C1** [Workers AI: JSON mode](https://developers.cloudflare.com/workers-ai/features/json-mode/)

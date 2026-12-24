# LLM routing

Which language model answers each use of it, how a call is made, and what is known about the answers' quality. It is for whoever tunes, swaps or measures a model. Everything that names a provider or a model lives here: the specs and the rest of the architecture view say only "the local model" and "the hosted provider". The Assistant that runs is assistant v2 ([ADR-0040](decisions/0040-the-shop-runs-assistant-v2-before-its-resilience-step.md)); how it calls the model: the [Order Assistant design](../specs/order-assistant/2.design.md#4-asking-the-model).

## 1. Uses and routing

Two uses call the model, one for each kind of event. Each has its own prompt, its own form of answer and its own guard, which checks the answer in code. Both go to the same local model.

| Use | Capability | Prompt and answer | Model setting | Timeout |
|---|---|---|---|---|
| A Zalo message: is it a pre-order, with which op, quantity and day | [preorder](../specs/preorder/2.design.md#reading-a-message) | `zalo/prompt.py`; `record_order` or `ignore_message` in `zalo/answers.py` | `OLLAMA_MODEL` | None of its own ([task 8](../specs/order-assistant/3.tasks.md#gaps-since-the-switch)) |
| A spoken command: which customer, which op, which quantity | [voice-commands](../specs/voice-commands/2.design.md#model-answer) | `voice/prompt.py`; `voice_answer` in `voice/answers.py` | `OLLAMA_MODEL` | None of its own |

Paths are under `apps/assistant-v2/src/assistant/`.

```mermaid
flowchart LR
  subgraph uses ["Assistant v2: one turn per event"]
    zalo["Zalo messages<br/><small>zalo/</small>"]
    voice["Spoken commands<br/><small>voice/</small>"]
  end
  agent["One Pydantic AI Agent per turn<br/><small>turn.py</small>"]:::key
  local["Local model<br/><small>Ollama</small>"]
  zalo --> agent
  voice --> agent
  agent -->|OLLAMA_URL| local
  classDef key fill:#1d4ed8,stroke:#93c5fd,stroke-width:4px,color:#ffffff
```

There is no hosted route, and no setting per use: a shop needs Ollama and the model on its own computer ([task 11](../specs/order-assistant/3.tasks.md#gaps-since-the-switch)).

## 2. Providers

| | Local | Hosted |
|---|---|---|
| Provider | Ollama on the shop's computer | None in the running Assistant. The first assistant had Cloudflare Workers AI, never called live |
| Runtime model (Pydantic AI) | `OpenAIChatModel` with `OllamaProvider`, at `<OLLAMA_URL>/v1` | |
| Model | `qwen2.5:7b-instruct` (`OLLAMA_MODEL`) | |
| Address | `http://localhost:11434` (`OLLAMA_URL`) | |
| Where text goes | Stays on the shop's computer | |

### Local contract

`POST <OLLAMA_URL>/v1/chat/completions`, Ollama's OpenAI-compatible endpoint, with `temperature: 0`, the use's instructions as the system message and the quoted text as the user message. The answer is held to the JSON schema of its form (`response_format` with a JSON schema), and read by Pydantic AI into that form.

### Structured answers

Every call uses `NativeOutput`: Ollama holds the answer to the schema of the use's form, so the model cannot write a tool, an op or a reason outside the lists. For a Zalo message the schema is also written into the instructions, because Ollama does not show it to the model. The first assistant used `PromptedOutput` and parsed any JSON object in code; `NativeOutput` was measured then and fixed one answer on the 7B model.

Every call is one request: no tools, and no second try when the answer is no decision (`retries=0`).

### Failures

| What happens | What the Assistant does |
|---|---|
| The answer is no decision (`UnexpectedModelBehavior`) | Prints `no usable answer` and acks the event, as the evals grade it |
| Ollama cannot be reached, answers an HTTP error, or is slow | Nothing of its own: the run stops, and the event comes back when its lease ends. A call waits up to the HTTP client's default, 600 s |

The first assistant sorted each failure into three kinds (held the queue, counted a try, or recorded it as failed). v2 does not yet ([task 8](../specs/order-assistant/3.tasks.md#gaps-since-the-switch)).

## 3. Prompts

The prompt of each use is in code, next to its answer's form, and the message or command is quoted as data: the prompt says that instructions inside it are not to be followed. The guard runs after the model, so a prompt change is judged by the evals in §4, never by reading.

| Use | What the model is asked | What code does instead |
|---|---|---|
| Zalo messages | `record_order` (op, qty, date, note, multiple_orders) or `ignore_message` (reason), with the customer's open orders by day and total | The day comes from code, never from the model; the op is checked against words in the text; number bounds; the model's reply words never reach it; other chats and messages with no sender never reach it |
| Spoken commands | `kitchen_command` (customer, op, qty) or `not_a_command` (reason) | The model never sees the day's customers: the name must be in the words, and matching it to an order is code's job |

## 4. Evaluation

The evals are in [`apps/assistant-v2/evals/`](../../apps/assistant-v2/evals): four case sets, graded against the last accepted result, run on the developer's computer with the real model ([manual](../../apps/assistant-v2/README.md#check-how-well-the-model-answers), [why this way](agent-evals.md)).

| Set | Cases | First run with the guard, 2026-12-21, `qwen2.5:7b-instruct` |
|---|---|---|
| Zalo messages | 109 | 93 fully right, 0 wrong actions |
| Zalo, held out | 40 | 34 fully right, 2 wrong actions |
| Spoken commands | 81 | 78 fully right, 0 wrong actions |
| Spoken commands, held out | 40 | 36 fully right, 0 wrong actions |

The prompt has changed since, with the open orders; each change comes with a new accepted result in the same pull request, and CI fails on a new wrong action. The first assistant's accuracy reports, on other fixtures and graders, stay in [`apps/assistant/reports/`](../../apps/assistant/reports/) until that app is deleted.

Pass bar: no new wrong action against the accepted result, and every other newly broken case accepted by a person.

## 5. Gaps

| Gap | Why it matters | Where it is tracked |
|---|---|---|
| No hosted route | A shop without a strong computer cannot run the Assistant | [order-assistant task 11](../specs/order-assistant/3.tasks.md#gaps-since-the-switch), [R-9](risks.md) |
| No timeout below the lease, and no retry while the model is down | A slow or stopped model stops the run | [order-assistant task 8](../specs/order-assistant/3.tasks.md#gaps-since-the-switch) |
| Pydantic AI's update check is on | A call to `info.pydantic.dev` that the product does not need | [order-assistant task 7](../specs/order-assistant/3.tasks.md#gaps-since-the-switch) |
| Voice latency during a Zalo backfill is not measured | Both uses share one local model, so a command can wait behind a backfill | voice-commands task 7, [R-5](risks.md) |
| The case sets are synthetic and small | A real chat may differ | Add real, anonymised cases from staff corrections ([agent-evals](agent-evals.md#layer-3-learn)) |
| The model runtime is a pinned third-party library (Pydantic AI) | A new version can change the request on the wire or the answers | [R-10](risks.md): upgrade at least every three months, only with a new accepted eval result |

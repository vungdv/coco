# Assistant v2

The redesign of the [assistant](../assistant/README.md). So far it does one thing: it reads events from a file, each one a [CloudEvent](https://cloudevents.io/), and asks the model about each. An event is a Zalo message, or a command the chef spoke to the board, already turned into text. Each kind has its own prompt, and the result is printed. The current assistant is still the one that runs.

## Setup

Install [uv](https://docs.astral.sh/uv/), then:

```bash
cd apps/assistant-v2
uv sync
```

## Run

[Ollama](https://ollama.com) must be running, with the model pulled (`ollama pull qwen2.5:7b-instruct`).

```bash
uv run assistant
# record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False
# ...
# kitchen_command: customer='Mai' op=total qty=4
# ...
```

It handles the events in [tests/data/input.jsonl](tests/data/input.jsonl) in order, one event on each line, and prints one line for each. Edit that file to try other messages and commands. Use invented ones only, because the file is in git.

The event's `type` decides what the model is asked:

| `type` | Who makes the event | Prompt | The model answers with |
|---|---|---|---|
| `intake.zalo.message.v1` | The Zalo reader ([schema](../zalo-reader/contracts/intake.zalo.message.v1.schema.json)) | [prompt.py](src/assistant/prompt.py) | A call to `record_order` or `ignore_message` |
| `intake.voice.command.v1` | The database, when the chef speaks ([`send_voice_command`](../../supabase/migrations/20261218010000_voice_command_queue.sql)) | [voice_prompt.py](src/assistant/voice_prompt.py) | A JSON object: `kitchen_command` or `not_a_command` |

In a Zalo message, day words such as "mai" (tomorrow) count from the event's `time`, not from the day of the run. For a spoken command, the model sees only the words, never the day's customers that the event also lists. It could "correct" a misheard name to the wrong person.

The [checks the current assistant makes](../assistant/src/assistant/order_assistant/voice/checks.py) on the answer to a spoken command, such as that the name and the number were really said, are not here yet.

An event of any other type stops the run with an error, before the model is asked about it.

To use another address or model, set `OLLAMA_URL` or `OLLAMA_MODEL`. To hide the library's banner, set `PYDANTIC_AI_NO_BANNER=1`.

## See what a run did

Start the [local observability stack](../../local/obs/README.md) first. Then each run sends a trace (the model call, its time and tokens, and the tool it chose for a Zalo message) and its token counts. The [AI Observability dashboard](http://localhost:3000/d/ai-observability) sums them up. A run joins the trace named in the event's `traceparent`. To read one run, open Grafana's **Explore**, pick Tempo and search for the service `assistant-v2`.

The words of a message or command are never sent, so a trace shows which tool was called but not with what values.

Without the stack, a run still answers, but it prints export errors and takes several seconds longer to end. To send nothing, set `OTEL_SDK_DISABLED=true`. To send elsewhere, set `OTEL_EXPORTER_OTLP_ENDPOINT`.

## Checks

```bash
uv run ruff check .
uv run mypy
uv run pytest
```

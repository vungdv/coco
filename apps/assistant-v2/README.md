# Assistant v2

The redesign of the [assistant](../assistant/README.md). So far it does one thing: it reads events from a file, each one a Zalo message as a [CloudEvent](https://cloudevents.io/), and asks the model about each. The tool the model calls prints the result. The current assistant is still the one that runs.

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
```

It handles the events in [tests/data/input.jsonl](tests/data/input.jsonl) in order, one event on each line, and prints one line for each. Edit that file to try other messages. Use invented messages only, because the file is in git.

Each event has the shape that the Zalo reader publishes ([its schema](../zalo-reader/contracts/intake.zalo.message.v1.schema.json)). Day words such as "mai" (tomorrow) count from the event's `time`, not from the day of the run. An event of any other type stops the run with an error, before the model is asked about it.

To use another address or model, set `OLLAMA_URL` or `OLLAMA_MODEL`. To hide the library's banner, set `PYDANTIC_AI_NO_BANNER=1`.

## See what a run did

Start the [local observability stack](../../local/obs/README.md) first. Then each run sends a trace (the model call, its time and tokens, and the tool it chose) and its token counts. The [AI Observability dashboard](http://localhost:3000/d/ai-observability) sums them up. A run joins the trace named in the event's `traceparent`. To read one run, open Grafana's **Explore**, pick Tempo and search for the service `assistant-v2`.

The message text is never sent, so a trace shows which tool was called but not with what values.

Without the stack, a run still answers, but it prints export errors and takes several seconds longer to end. To send nothing, set `OTEL_SDK_DISABLED=true`. To send elsewhere, set `OTEL_EXPORTER_OTLP_ENDPOINT`.

## Checks

```bash
uv run ruff check .
uv run mypy
uv run pytest
```

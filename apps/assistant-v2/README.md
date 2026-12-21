# Assistant v2

The redesign of the [assistant](../assistant/README.md). So far it does one thing: it asks the model about one message, and the tool the model calls prints the result. The current assistant is still the one that runs.

## Setup

Install [uv](https://docs.astral.sh/uv/), then:

```bash
cd apps/assistant-v2
uv sync
```

## Run

[Ollama](https://ollama.com) must be running, with the model pulled (`ollama pull qwen2.5:7b-instruct`).

```bash
uv run assistant "mai cho chị 2 phần"
# record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False
```

To use another address or model, set `OLLAMA_URL` or `OLLAMA_MODEL`. To hide the library's banner, set `PYDANTIC_AI_NO_BANNER=1`.

## See what a run did

Start the [local observability stack](../../local/obs/README.md) first. Then each run sends a trace (the model call, its time and tokens, and the tool it chose) and its token counts. The [AI Observability dashboard](http://localhost:3000/d/ai-observability) sums them up. To read one run, open Grafana's **Explore**, pick Tempo and search for the service `assistant-v2`.

The message text is never sent, so a trace shows which tool was called but not with what values.

Without the stack, a run still answers, but it prints export errors and takes several seconds longer to end. To send nothing, set `OTEL_SDK_DISABLED=true`. To send elsewhere, set `OTEL_EXPORTER_OTLP_ENDPOINT`.

## Checks

```bash
uv run ruff check .
uv run mypy
uv run pytest
```

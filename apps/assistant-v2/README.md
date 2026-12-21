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

## Checks

```bash
uv run ruff check .
uv run mypy
uv run pytest
```

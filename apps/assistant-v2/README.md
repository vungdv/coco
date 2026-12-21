# Assistant v2

The redesign of the [assistant](../assistant/README.md). It has no features yet; the current assistant is still the one that runs.

## Setup

Install [uv](https://docs.astral.sh/uv/), then:

```bash
cd apps/assistant-v2
uv sync
```

## Checks

```bash
uv run ruff check .
uv run mypy
uv run pytest
```

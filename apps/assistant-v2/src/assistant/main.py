"""Command line: `uv run assistant` handles the events in `tests/data/input.jsonl`, in order, and prints
each decision."""

import os
from collections.abc import Iterator
from pathlib import Path

from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider

from assistant.event import CloudEvent
from assistant.telemetry import telemetry
from assistant.turn import run_turn

INPUT = Path("tests/data/input.jsonl")  # from apps/assistant-v2, where the command runs


def load_events(path: Path) -> Iterator[CloudEvent]:
    """The events of a JSON Lines file: one CloudEvent on each line."""
    for line in path.read_bytes().splitlines():
        if line.strip():
            yield CloudEvent.model_validate_json(line)


def model_from_env() -> OpenAIChatModel:
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    return OpenAIChatModel(
        os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"), provider=OllamaProvider(base_url=f"{url}/v1")
    )


def main() -> None:
    model = model_from_env()

    with telemetry():
        for event in load_events(INPUT):
            print(run_turn(model, event))

"""Command line: `uv run assistant` handles the events waiting in the restaurant's event queue in Supabase, and stops
when no event is left. It only sets things up: it reads the settings, makes the real model and adapters, starts
telemetry, and runs the worker (assistant.worker)."""

import os

from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider

from assistant import worker
from assistant.adapters.event_queue import EventQueueClient
from assistant.handler import EventHandler
from assistant.telemetry import telemetry


def model_from_env() -> OpenAIChatModel:
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    return OpenAIChatModel(
        os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"), provider=OllamaProvider(base_url=f"{url}/v1")
    )


def queue_from_env() -> EventQueueClient:
    missing = [k for k in ("SUPABASE_URL", "SUPABASE_API_KEY") if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"set {' and '.join(missing)}")
    return EventQueueClient(os.environ["SUPABASE_URL"], os.environ["SUPABASE_API_KEY"])


def main() -> None:
    handler = EventHandler(model_from_env())

    with queue_from_env() as queue, telemetry():
        worker.run(queue, handler)

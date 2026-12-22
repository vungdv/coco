"""Command line: `uv run assistant` handles the events waiting in the restaurant's event queue in Supabase, and stops
when no event is left. It only sets things up: it reads the settings, makes the real model and adapters, starts
telemetry, and runs the worker (assistant.worker)."""

import os

from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider

from assistant import voice, worker, zalo
from assistant.adapters.event_queue import EventQueueClient
from assistant.adapters.order_book import OrderBookClient
from assistant.handler import DecisionHandler, EventHandler
from assistant.telemetry import telemetry
from assistant.voice.handler import VoiceHandler
from assistant.zalo.handler import ZaloHandler


def model_from_env() -> OpenAIChatModel:
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    return OpenAIChatModel(
        os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"), provider=OllamaProvider(base_url=f"{url}/v1")
    )


def supabase_from_env() -> tuple[str, str]:
    """The Supabase project and the restaurant's key, which both the queue and the order book are reached with."""
    missing = [k for k in ("SUPABASE_URL", "SUPABASE_API_KEY") if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"set {' and '.join(missing)}")
    return os.environ["SUPABASE_URL"], os.environ["SUPABASE_API_KEY"]


def queue_from_env() -> EventQueueClient:
    return EventQueueClient(*supabase_from_env())


def order_book_from_env() -> OrderBookClient:
    return OrderBookClient(*supabase_from_env())


def main() -> None:
    with queue_from_env() as queue, order_book_from_env() as order_book, telemetry():
        handlers: dict[str, DecisionHandler] = {
            zalo.ORDER_MESSAGE_V1: ZaloHandler(order_book),
            voice.COMMAND_V1: VoiceHandler(),
        }
        worker.run(queue, EventHandler(model_from_env(), handlers))

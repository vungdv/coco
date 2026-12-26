"""Command line: `uv run assistant` handles the events of the restaurant's event queue in Supabase as they come, until
Ctrl+C, a closed terminal or `kill` stops it after the event in hand (assistant.shutdown). It only sets things up: it
reads the settings, makes the real model and adapters, catches the signals, starts the log and telemetry, and runs the
worker (assistant.worker). A crash in native code (SIGSEGV, SIGFPE, SIGABRT, SIGBUS, SIGILL) cannot be handled;
faulthandler writes the Python traceback of every thread to stderr before the process dies."""

import faulthandler
import os

from opentelemetry.metrics import Meter
from pydantic_ai.models import Model

from assistant import voice, worker, zalo
from assistant.adapters.event_queue import EventQueueClient
from assistant.adapters.http import NO_METER
from assistant.adapters.model import ollama_model
from assistant.adapters.order_book import OrderBookClient
from assistant.shutdown import Shutdown
from assistant.telemetry import telemetry
from assistant.telemetry.log import start_log
from assistant.telemetry.numbers import AssistantNumbers
from assistant.voice.handler import VoiceHandler
from assistant.zalo.handler import ZaloHandler


def model_from_env() -> Model:
    return ollama_model(
        os.environ.get("OLLAMA_URL", "http://localhost:11434"), os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct")
    )


def supabase_from_env() -> tuple[str, str]:
    """The Supabase project and the restaurant's key, which both the queue and the order book are reached with."""
    missing = [k for k in ("SUPABASE_URL", "SUPABASE_API_KEY") if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"set {' and '.join(missing)}")
    return os.environ["SUPABASE_URL"], os.environ["SUPABASE_API_KEY"]


def queue_from_env(meter: Meter = NO_METER) -> EventQueueClient:
    return EventQueueClient(*supabase_from_env(), meter=meter)


def order_book_from_env(meter: Meter = NO_METER) -> OrderBookClient:
    return OrderBookClient(*supabase_from_env(), meter=meter)


def main() -> None:
    faulthandler.enable()  # first, so a crash during setup also shows where it happened
    os.environ["PYDANTIC_AI_NO_VERSION_CHECK"] = "1"  # the library's own switch, read at each run (order-intake 4.6)
    supabase_from_env()  # before the telemetry starts, so a missing setting stops the command at once
    start_log()
    shutdown = Shutdown()
    # The signals are caught first, so a stop during setup ends the run before it takes an event.
    with (
        shutdown.on_signals(),
        telemetry() as meter,
        queue_from_env(meter) as queue,
        order_book_from_env(meter) as order_book,
    ):
        handlers: dict[str, worker.DecisionHandler] = {
            zalo.ORDER_MESSAGE_V1: ZaloHandler(order_book),
            voice.COMMAND_V1: VoiceHandler(order_book, queue),
        }

        worker.run(queue, model_from_env(), order_book, handlers, shutdown.stop, AssistantNumbers(meter))
    if shutdown.signal is not None:
        raise SystemExit(shutdown.exit_code())

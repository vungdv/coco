"""Command line: `uv run assistant` handles the events of the restaurant's event queue in Supabase as they come, until
Ctrl+C, a closed terminal or `kill` stops it after the event in hand (assistant.shutdown). It only sets things up: it
reads the settings, makes the real model and adapters, catches the signals, starts the log and telemetry, logs what it
wired and which systems answer (ADR-0032), and runs the worker (assistant.worker). A crash in native code (SIGSEGV,
SIGFPE, SIGABRT, SIGBUS, SIGILL) cannot be handled; faulthandler writes the Python traceback of every thread to stderr
before the process dies."""

import faulthandler
import os
from collections.abc import Mapping

from opentelemetry.metrics import Meter
from pydantic_ai.models import Model

from assistant import backoff, voice, worker, zalo
from assistant.adapters import http, model
from assistant.adapters.event_queue import EventQueueClient
from assistant.adapters.http import NO_METER
from assistant.adapters.model import ollama_model
from assistant.adapters.model_check import OllamaCheck
from assistant.adapters.order_book import OrderBookClient
from assistant.dependencies import Dependencies
from assistant.shutdown import Shutdown
from assistant.telemetry import health_log, telemetry
from assistant.telemetry.log import start_log
from assistant.telemetry.numbers import AssistantNumbers
from assistant.voice.handler import VoiceHandler
from assistant.zalo.guard import MAX_DAYS_AHEAD, MAX_QTY
from assistant.zalo.handler import ZaloHandler

# What the Assistant works within, for the start log.
LIMITS = {
    "supabase_call_seconds": http.TIMEOUT_SECONDS,
    "model_seconds": model.TIMEOUT_SECONDS,
    "longest_wait_seconds": backoff.LONGEST_SECONDS,
    "days_ahead": MAX_DAYS_AHEAD,
    "quantity": MAX_QTY,
}


def ollama_from_env() -> tuple[str, str]:
    """Where Ollama is, and the model's name."""
    return os.environ.get("OLLAMA_URL", "http://localhost:11434"), os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct")


def model_from_env() -> Model:
    return ollama_model(*ollama_from_env())


def model_check_from_env() -> OllamaCheck:
    return OllamaCheck(*ollama_from_env())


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


def log_start(handlers: Mapping[str, worker.DecisionHandler], dependencies: Dependencies) -> None:
    """What was wired, then what answers. A system that does not answer is an error in the log, and the run goes on."""
    health_log.wired(supabase_from_env()[0], LIMITS)
    for handler in handlers.values():
        health_log.intent_wired(handler.intent, handler.version, "ollama", ollama_from_env()[1])
    health_log.dependencies_checked(dependencies.results())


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
        # The names are those of the start log, `/readyz` and the monitoring's `dependency` label.
        dependencies = Dependencies(
            {"event_queue": queue, "order_book": order_book, "model": model_check_from_env()},
        )
        log_start(handlers, dependencies)
        worker.run(queue, model_from_env(), order_book, handlers, shutdown.stop, AssistantNumbers(meter))
    if shutdown.signal is not None:
        raise SystemExit(shutdown.exit_code())

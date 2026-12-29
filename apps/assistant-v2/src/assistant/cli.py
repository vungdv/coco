"""Command line: `uv run assistant` handles the events of the restaurant's event queue in Supabase as they come, until
Ctrl+C, a closed terminal or `kill` stops it after the event in hand (assistant.shutdown). It only sets things up: it
reads the settings, makes the real model and adapters, catches the signals, starts the log and telemetry, answers
`/livez` and `/readyz` (assistant.health), logs what it wired and which systems answer (ADR-0032), and runs the worker
(assistant.worker). A crash in native code (SIGSEGV, SIGFPE, SIGABRT, SIGBUS, SIGILL) cannot be handled; faulthandler
writes the Python traceback of every thread to stderr before the process dies."""

import faulthandler
import os
from collections.abc import Mapping

from opentelemetry.metrics import Meter
from pydantic_ai.models import Model

from assistant import backoff, preorder, voice, worker
from assistant.adapters import http, model
from assistant.adapters.event_queue import EventQueueClient
from assistant.adapters.http import NO_METER
from assistant.adapters.model import ollama_model
from assistant.adapters.model_check import OllamaCheck
from assistant.adapters.order_book import OrderBookClient
from assistant.dependencies import Dependencies, Dependency
from assistant.health import Health, HealthServer
from assistant.preorder.guard import MAX_DAYS_AHEAD, MAX_QTY
from assistant.preorder.handler import PreorderHandler
from assistant.progress import Progress
from assistant.shutdown import Shutdown
from assistant.telemetry import health_log, telemetry
from assistant.telemetry.log import start_log
from assistant.telemetry.numbers import AssistantNumbers
from assistant.voice.handler import VoiceHandler

# What the Assistant works within, for the start log.
LIMITS = {
    "supabase_call_seconds": http.TIMEOUT_SECONDS,
    "model_seconds": model.TIMEOUT_SECONDS,
    "longest_wait_seconds": backoff.LONGEST_SECONDS,
    "days_ahead": MAX_DAYS_AHEAD,
    "quantity": MAX_QTY,
}

# How long the loop can be busy with one step and not hang: the model, and two calls to Supabase that each take their
# whole limit to connect, to send and to answer. The 30 s more are for a name lookup, which no limit of ours ends, and
# for a host with several silent addresses, as the limit to connect counts for each. No wait of the loop is as long.
LONGEST_STEP_SECONDS = model.TIMEOUT_SECONDS + 2 * 3 * http.TIMEOUT_SECONDS + 30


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


def health_server_from_env(health: Health) -> HealthServer:
    """The server of `/livez` and `/readyz`. A port that is taken stops the command: an Assistant may run already."""
    port = os.environ.get("HEALTH_PORT") or "8081"
    if not (port.isascii() and port.isdigit() and int(port) <= 65535):
        raise SystemExit("HEALTH_PORT must be a port number, 0 to 65535")
    try:
        return HealthServer(health, int(port))
    except OSError as error:
        raise SystemExit(f"HEALTH_PORT {port}: {error.strerror}; is another Assistant running?") from None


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
        # In priority order: the chef waits at the board, so no Zalo message is taken while a spoken command waits.
        handlers: dict[str, worker.DecisionHandler] = {
            voice.COMMAND_V1: VoiceHandler(order_book, queue),
            preorder.ZALO_MESSAGE_V1: PreorderHandler(order_book),
        }
        # The names are those of the start log, `/readyz` and the monitoring's `dependency` label.
        systems: dict[str, Dependency] = {
            "event_queue": queue,
            "order_book": order_book,
            "model": model_check_from_env(),
        }
        progress = Progress()
        with (
            Dependencies(systems) as dependencies,  # ends before the clients close and the last numbers are sent
            health_server_from_env(Health(progress, dependencies, longest_step=LONGEST_STEP_SECONDS)),
        ):
            log_start(handlers, dependencies)
            numbers = AssistantNumbers(meter)
            numbers.watch_dependencies(dependencies.results)
            with progress.running(shutdown.stop):
                worker.run(queue, model_from_env(), order_book, handlers, shutdown.stop, numbers, progress)
    if shutdown.signal is not None:
        raise SystemExit(shutdown.exit_code())

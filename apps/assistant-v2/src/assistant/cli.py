"""Command line: `uv run assistant` takes the events waiting in the restaurant's event queue in Supabase, prints a
decision for each and removes it, and stops when no event is left."""

import os

from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider

from assistant.adapters.event_queue import EventQueue
from assistant.event import CloudEvent
from assistant.telemetry import telemetry
from assistant.turn import run_turn

# In priority order, as the current assistant asks: while a spoken command waits, no Zalo message is taken.
INBOXES = ("inbox.voice", "inbox.zalo")


def model_from_env() -> OpenAIChatModel:
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    return OpenAIChatModel(
        os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"), provider=OllamaProvider(base_url=f"{url}/v1")
    )


def queue_from_env() -> EventQueue:
    missing = [k for k in ("SUPABASE_URL", "SUPABASE_API_KEY") if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"set {' and '.join(missing)}")
    return EventQueue(os.environ["SUPABASE_URL"], os.environ["SUPABASE_API_KEY"])


def main() -> None:
    model = model_from_env()

    with queue_from_env() as queue, telemetry():
        while delivery := queue.consume(INBOXES):
            print(decide(model, delivery.event))
            # Removed only once its decision is out: an event whose turn raised comes back when its lease runs out.
            queue.ack(delivery)


def decide(model: OpenAIChatModel, event: CloudEvent) -> str:
    """The decision about one event, or why there is none. The model gives the same answer to the same event, so an
    event it cannot answer would come back and stop every later run: it is printed and removed like any other."""
    try:
        return str(run_turn(model, event))
    # The errors the evals grade "no usable answer": an answer that is no decision, or an event of a type the agent does
    # not read. Only the kind is printed, never the message: it may quote the customer's words (Q-SEC-4).
    except (UnexpectedModelBehavior, ValueError) as error:
        return f"no usable answer: {type(error).__name__}"

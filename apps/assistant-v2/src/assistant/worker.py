"""The loop that delivers the waiting events, one at a time, and removes each once it is handled. It runs until it is
asked to stop: when no event is waiting, it logs `no_event` and asks again a second later
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.1).

Handling one event: the agent gives a decision, then the handler of the event's kind carries it out. Each kind has its
own handler, in its own package (zalo/handler.py, voice/handler.py): a Zalo decision is saved as an order line, and a
spoken command changes an order and answers the chef. The command line gives each kind its handler."""

import threading
from collections.abc import Mapping
from typing import Protocol

from httpx2 import ReadError, RemoteProtocolError
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.event_queue import EventQueue
from assistant.handled import Handled
from assistant.order_book import OrderBook
from assistant.telemetry import log
from assistant.telemetry.propagation import in_trace_of
from assistant.turn import run_turn

# In priority order, as the current assistant asks: while a spoken command waits, no Zalo message is taken.
INBOXES = ("inbox.voice", "inbox.zalo")

# How long the loop waits before it asks again, when no event is waiting.
IDLE_SECONDS = 1.0


class DecisionHandler(Protocol):
    """Carries out the decisions about one kind of event."""

    @property
    def intent(self) -> str:
        """The name of the kind's rules, for the log."""
        ...

    @property
    def version(self) -> int:
        """Raised on any change to what the kind's rules decide or do (ADR-0019 rule 10)."""
        ...

    def handle(self, event: CloudEvent, decision: Decision) -> Handled:
        """Carry out the decision, and say what became of the event. Raises when it could not be done: the event must
        then stay in the queue."""
        ...

    def no_answer(self, event: CloudEvent) -> Handled:
        """The same, for an event the agent gave no usable answer to: whoever waits for an answer must still get one."""
        ...


def _handle(event: CloudEvent, model: Model, order_book: OrderBook, handlers: Mapping[str, DecisionHandler]) -> None:
    """Handle one event and log what became of it. Raises when it cannot be handled, such as a model that cannot be
    asked or an order book that refuses the line; that is logged too, so the event can be found by its key.

    The model gives the same answer to the same event, so an event it cannot answer would come back and stop every
    later run: it is logged like any other, and the worker removes it."""
    handler = handlers.get(event.type)  # None for a type the agent does not read: nobody waits for its answer
    intent = {"intent": handler.intent, "intent_version": handler.version} if handler else {}
    decision: Decision | Exception
    with in_trace_of(event.traceparent):  # what is done, and its log line, are in the event's trace, with its turn
        try:
            try:
                decision = run_turn(model, event, order_book)
            # The errors the evals grade "no usable answer": an answer that is no decision, or an event of a type the
            # agent does not read.
            except (UnexpectedModelBehavior, ValueError) as error:
                decision = error
                handled = handler.no_answer(event) if handler else Handled("failed", "unknown type")
            else:
                handled = handlers[event.type].handle(event, decision)
        except Exception as error:
            log.event_not_handled(event, intent, error)
            raise
        log.event_handled(event, intent, decision, handled)


def run(
    queue: EventQueue,
    model: Model,
    order_book: OrderBook,
    handlers: Mapping[str, DecisionHandler],
    stop: threading.Event,
) -> None:
    """Handle each event as it comes and log its line; when none is waiting, log `no_event` and wait. The turn
    reads the order book; the handlers write to it. When the queue drops the connection while it is asked for an event,
    it is asked again. An event is removed only once it is handled: when handling or removing it raises, the run stops
    and the event comes back when its lease runs out. Once `stop` is set, the run ends after the event in hand, or at
    once while it waits."""
    while not stop.is_set():
        try:
            delivery = queue.consume(INBOXES)
        except (ReadError, RemoteProtocolError) as error:  # a connection that was reset, or closed with no answer
            # TODO: implement a retry with backoff, and a dead-letter queue for events that cannot be handled.
            log.take_failed(error)
            continue
        if delivery is None:
            log.no_event()
            stop.wait(IDLE_SECONDS)
            continue
        _handle(delivery.event, model, order_book, handlers)
        queue.ack(delivery)

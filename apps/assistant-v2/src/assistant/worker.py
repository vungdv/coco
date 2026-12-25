"""The loop that delivers the waiting events, one at a time, and removes each once it is handled. It runs until it is
asked to stop: when no event is waiting, it logs `no_event` and asks again a second later
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.1). No failure ends it: an event that cannot be
handled goes back to the queue, and the loop waits a little longer after each failure in a row
(docs/specs/order-assistant/2.design-worker-failures.md, 4).

Handling one event: the agent gives a decision, then the handler of the event's kind carries it out. Each kind has its
own handler, in its own package (zalo/handler.py, voice/handler.py): a Zalo decision is saved as an order line, and a
spoken command changes an order and answers the chef. The command line gives each kind its handler."""

import threading
from collections.abc import Callable, Mapping
from typing import Protocol

from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from assistant.backoff import Backoff
from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.event_queue import Delivery, EventQueue
from assistant.failures import Unavailable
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

    def too_late(self, event: CloudEvent) -> Handled | None:
        """What became of an event whose time has passed, or None for one that is still to be handled. It is asked
        before the model is, on every try, so an event with a deadline is not tried without end."""
        ...

    def handle(self, event: CloudEvent, decision: Decision) -> Handled:
        """Carry out the decision, and say what became of the event. Raises when it could not be done: the event must
        then stay in the queue."""
        ...

    def no_answer(self, event: CloudEvent) -> Handled:
        """The same, for an event the agent gave no usable answer to: whoever waits for an answer must still get one."""
        ...


def _handle(event: CloudEvent, model: Model, order_book: OrderBook, handlers: Mapping[str, DecisionHandler]) -> bool:
    """Handle one event and log what became of it. False when it could not be handled, such as a model that cannot be
    asked or an order book that refuses the line; that is logged too, so the event can be found by its key.

    The model gives the same answer to the same event, so an event it cannot answer would come back without end: it is
    logged like any other, and the worker removes it."""
    handler = handlers.get(event.type)  # None for a type the agent does not read: nobody waits for its answer
    intent = {"intent": handler.intent, "intent_version": handler.version} if handler else {}
    with in_trace_of(event.traceparent):  # what is done, and its log line, are in the event's trace, with its turn
        try:
            decision, handled = _carry_out(event, model, order_book, handler)
        except Exception as error:  # any error: a new component must not need a change here (ADR-0041)
            log.event_not_handled(event, intent, error)
            return False
        log.event_handled(event, intent, decision, handled)
        return True


def _carry_out(
    event: CloudEvent, model: Model, order_book: OrderBook, handler: DecisionHandler | None
) -> tuple[Decision | Exception | None, Handled]:
    """What was decided about the event, and what became of it. The decision is the error when the agent gave no usable
    answer, and None when it was not asked."""
    if handler and (late := handler.too_late(event)):
        return None, late
    try:
        decision = run_turn(model, event, order_book)
    # The errors the evals grade "no usable answer": an answer that is no decision, or an event of a type the agent does
    # not read.
    except (UnexpectedModelBehavior, ValueError) as error:
        return error, handler.no_answer(event) if handler else Handled("failed", "unknown type")
    assert handler is not None  # the turn refuses a type with no handler
    return decision, handler.handle(event, decision)


def _settle(settle: Callable[[Delivery], None], delivery: Delivery, backoff: Backoff, stop: threading.Event) -> None:
    """Remove the event or give it back, trying until the queue answers. The queue takes a late answer while nobody else
    has the event. When it refuses, as when the lease was lost, someone else has the event or its lease will end, so
    there is nothing more to do: an event handled again is a replay, never a second line."""
    while True:
        try:
            return settle(delivery)
        except Unavailable as error:
            log.settle_failed(delivery.event, error)
            if stop.wait(backoff.next()):
                return
        except Exception as error:
            log.settle_failed(delivery.event, error)
            return


def run(
    queue: EventQueue,
    model: Model,
    order_book: OrderBook,
    handlers: Mapping[str, DecisionHandler],
    stop: threading.Event,
) -> None:
    """Handle each event as it comes and log its line; when none is waiting, log `no_event` and wait. The turn
    reads the order book; the handlers write to it. An event is removed only once it is handled. One that could not be
    handled goes back before the wait, so that a spoken command that came meanwhile is taken first. Once `stop` is set,
    the run ends after the event in hand, or at once while it waits."""
    backoff = Backoff()
    while not stop.is_set():
        try:
            delivery = queue.consume(INBOXES)
        except Exception as error:
            log.take_failed(error)
            stop.wait(backoff.next())
            continue
        if delivery is None:
            backoff.reset()
            log.no_event()
            stop.wait(IDLE_SECONDS)
        elif _handle(delivery.event, model, order_book, handlers):
            _settle(queue.ack, delivery, backoff, stop)
            backoff.reset()
        else:
            # TODO: count the tries and give up at a limit, into a dead-letter queue (order-assistant task 8.2, 8.3).
            _settle(queue.release, delivery, backoff, stop)
            stop.wait(backoff.next())

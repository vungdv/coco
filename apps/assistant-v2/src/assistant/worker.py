"""The loop that delivers the waiting events, one at a time, and removes each once it is handled. It runs until it is
asked to stop: when no event is waiting, it logs `no_event` and asks again a second later
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.1). No failure ends it: an event that cannot be
handled goes back to the queue, and the loop waits a little longer after each failure in a row
(docs/specs/order-assistant/2.design-worker-failures.md, 4).

Handling one event: the handler of the event's kind says what the agent is asked, the agent gives a decision, then the
handler carries it out. Each kind has its own handler, in its own package (preorder/handler.py, voice/handler.py): a
customer's message is saved as an order line, and a spoken command changes an order and answers the chef. The command
line gives each kind its handler."""

import threading
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Protocol

from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from assistant.backoff import Backoff
from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.event_queue import Delivery, EventQueue
from assistant.failures import Unavailable
from assistant.handled import Handled, Outcome
from assistant.order_book import OrderBook
from assistant.pipeline import Pipeline
from assistant.progress import Progress
from assistant.question import Question
from assistant.telemetry import event_span, log
from assistant.telemetry.numbers import NO_NUMBERS, UNKNOWN_CHANNEL, UNKNOWN_TYPE, AssistantNumbers
from assistant.turn import run_turn

# How long the loop waits before it asks again, when no event is waiting.
IDLE_SECONDS = 1.0


class DecisionHandler(Protocol):
    """All the worker knows of one kind of event: what the agent is asked, and how its decision is carried out."""

    @property
    def intent(self) -> str:
        """The name of the kind's rules, for the log."""
        ...

    @property
    def version(self) -> int:
        """Raised on any change to what the kind's rules decide or do (ADR-0019 rule 10)."""
        ...

    @property
    def channel(self) -> str:
        """Where the kind's events come from, for the numbers. Its inbox is `inbox.<channel>`."""
        ...

    @property
    def outcomes(self) -> Iterable[Outcome]:
        """Every outcome the kind's events can have, for the numbers."""
        ...

    def question(self, event: CloudEvent) -> Question:
        """What the agent is asked about the event. Raises ValueError for an event it cannot read."""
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


def _handle(
    event: CloudEvent,
    model: Model,
    order_book: OrderBook,
    handlers: Mapping[str, DecisionHandler],
    numbers: AssistantNumbers,
    pipeline: Pipeline,
) -> bool:
    """Handle one event, and log and count what became of it. False when it could not be handled, such as a model that
    cannot be asked or an order book that refuses the line; that is logged too, so the event can be found by its key.

    The model gives the same answer to the same event, so an event it cannot answer would come back without end: it is
    logged like any other, and the worker removes it."""
    handler = handlers.get(event.type)  # None for a type the agent does not read: nobody waits for its answer
    intent = {"intent": handler.intent, "intent_version": handler.version} if handler else {}
    channel = handler.channel if handler else UNKNOWN_CHANNEL
    started = time.perf_counter()
    # What is done, and its log line, are in the event's trace, under one span with the turn.
    with event_span.event_span(event, f"inbox.{channel}" if handler else None) as span:
        try:
            decision, handled = _carry_out(event, model, order_book, handler)
        except Exception as error:  # any error: a new component must not need a change here (ADR-0041)
            log.event_not_handled(event, intent, error)
            event_span.failed(span, error)
            numbers.tried(channel, time.perf_counter() - started, error)
            if handler:
                pipeline.failed(handler.intent, error)
            return False
        log.event_handled(event, intent, decision, handled)
        event_span.handled(span, handled)
        numbers.tried(channel, time.perf_counter() - started)
        numbers.handled(channel, event, handled)
        if handler and decision is not None:  # an event that came too late was not tried, so it shows nothing
            pipeline.handled(handler.intent)
        return True


def _carry_out(
    event: CloudEvent, model: Model, order_book: OrderBook, handler: DecisionHandler | None
) -> tuple[Decision | Exception | None, Handled]:
    """What was decided about the event, and what became of it. The decision is the error when the agent gave no usable
    answer or does not read this type of event, and None when it was not asked."""
    if handler is None:
        return ValueError(f"the agent does not read {event.type} events"), UNKNOWN_TYPE
    if late := handler.too_late(event):
        return None, late
    try:
        decision = run_turn(model, handler.question, event, order_book)
    # The errors the evals grade "no usable answer": an answer that is no decision, or an event the agent cannot read.
    except (UnexpectedModelBehavior, ValueError) as error:
        return error, handler.no_answer(event)
    return decision, handler.handle(event, decision)


def _settle(
    settle: Callable[[Delivery], None],
    delivery: Delivery,
    backoff: Backoff,
    stop: threading.Event,
    step: Callable[[], None],
) -> None:
    """Remove the event or give it back, trying until the queue answers. The queue takes a late answer while nobody else
    has the event. When it refuses, as when the lease was lost, someone else has the event or its lease will end, so
    there is nothing more to do: an event handled again is a replay, never a second line."""
    while True:
        step()
        try:
            return settle(delivery)
        except Unavailable as error:
            log.settle_failed(delivery.event, error)
            step()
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
    numbers: AssistantNumbers = NO_NUMBERS,
    progress: Progress | None = None,
) -> None:
    """Handle each event as it comes and log its line; when none is waiting, log `no_event` and wait. The turn
    reads the order book; the handlers write to it. An event is removed only once it is handled. One that could not be
    handled goes back before the wait, so that a spoken command that came meanwhile is taken first. Once `stop` is set,
    the run ends after the event in hand, or at once while it waits.

    The order of `handlers` is the priority: while an event of the first one's inbox waits, none of a later inbox is
    taken.

    Each step and each wait says that the loop goes on, also while something is down: a wait is shorter than the time
    after which monitoring calls the Assistant stopped (monitoring 1.3), or `/livez` says that it hangs (ADR-0033)."""

    def step() -> None:
        numbers.progressed()
        if progress:
            progress.step()

    for handler in handlers.values():
        numbers.start_at_zero(handler.channel, handler.outcomes)
    numbers.start_at_zero(UNKNOWN_CHANNEL, [UNKNOWN_TYPE.outcome])
    inboxes = tuple(dict.fromkeys(f"inbox.{handler.channel}" for handler in handlers.values()))
    backoff = Backoff()
    pipeline = Pipeline(handler.intent for handler in handlers.values())
    while not stop.is_set():
        step()
        try:
            delivery = queue.consume(inboxes)
        except Exception as error:
            log.take_failed(error)
            pipeline.queue_failed(error)
            step()
            stop.wait(backoff.next())
            continue
        step()
        pipeline.queue_answered()
        if delivery is None:
            backoff.reset()
            log.no_event()
            stop.wait(IDLE_SECONDS)
        elif _handle(delivery.event, model, order_book, handlers, numbers, pipeline):
            _settle(queue.ack, delivery, backoff, stop, step)
            backoff.reset()
        else:
            # TODO: count the tries and give up at a limit, into a dead-letter queue (order-assistant task 8.2, 8.3).
            _settle(queue.release, delivery, backoff, stop, step)
            step()
            stop.wait(backoff.next())

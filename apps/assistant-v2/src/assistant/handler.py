"""What the Assistant does with one event from the queue: it asks the agent for a decision, then passes the decision to
the handler of the event's kind, which carries it out, and says what to print
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.1). The worker acks the event only after this.

Each kind has its own handler, in its own package (zalo/handler.py, voice/handler.py): a Zalo decision is saved as an
order line, and a spoken command will also answer the chef. The command line gives each kind its handler."""

from collections.abc import Mapping
from typing import Protocol

from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.telemetry.propagation import in_trace_of
from assistant.turn import run_turn


class DecisionHandler(Protocol):
    """Carries out the decisions about one kind of event."""

    def handle(self, event: CloudEvent, decision: Decision) -> str | None:
        """What was done, to print after the decision, or None when nothing was. It holds no message, name or note of
        the customer's (Q-SEC-4). Raises when it could not be done: the event must then stay in the queue."""
        ...


class EventHandler:
    """Handles one event at a time, with the model and the handler of each kind of event it is given."""

    def __init__(self, model: Model, handlers: Mapping[str, DecisionHandler]) -> None:
        self._model = model
        self._handlers = handlers  # by event type

    def handle(self, event: CloudEvent) -> str:
        """The line to print for one event: its decision and what was done with it, or why there is no decision. Raises
        on any other failure, such as a model that cannot be asked or an order book that refuses the line.

        The model gives the same answer to the same event, so an event it cannot answer would come back and stop every
        later run: it gets a line like any other, and the worker removes it."""
        try:
            decision = run_turn(self._model, event)
        # The errors the evals grade "no usable answer": an answer that is no decision, or an event of a type the agent
        # does not read. Only the kind is printed, never the message: it may quote the customer's words (Q-SEC-4).
        except (UnexpectedModelBehavior, ValueError) as error:
            return f"no usable answer: {type(error).__name__}"
        # The turn has read the event, so its type is one the agent reads; each such type has a handler.
        with in_trace_of(event.traceparent):  # what is done is in the event's trace, with its turn
            done = self._handlers[event.type].handle(event, decision)
        return str(decision) if done is None else f"{decision} -> {done}"

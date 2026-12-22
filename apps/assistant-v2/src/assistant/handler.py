"""What the Assistant does with one event from the queue: it asks the agent for a decision, turns the decision into an
order line, applies the line to the order book, and says what to print
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.1). The worker acks the event only after this."""

from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from assistant import zalo
from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.order_book import OrderBook, OrderLine
from assistant.telemetry.propagation import in_trace_of
from assistant.turn import run_turn
from assistant.zalo import lines as zalo_lines


class EventHandler:
    """Handles one event at a time, with the model and the order book it is given."""

    def __init__(self, model: Model, order_book: OrderBook) -> None:
        self._model = model
        self._order_book = order_book

    def handle(self, event: CloudEvent) -> str:
        """The line to print for one event: its decision and what the order book did with it, or why there is no
        decision. What the order book did holds only the order's day, total and op, never the line's message or name
        (Q-SEC-4). Raises on any other failure, such as a model that cannot be asked or an order book that refuses the
        line: the event must then stay in the queue.

        The model gives the same answer to the same event, so an event it cannot answer would come back and stop every
        later run: it gets a line like any other, and the worker removes it."""
        try:
            decision = run_turn(self._model, event)
        # The errors the evals grade "no usable answer": an answer that is no decision, or an event of a type the agent
        # does not read. Only the kind is printed, never the message: it may quote the customer's words (Q-SEC-4).
        except (UnexpectedModelBehavior, ValueError) as error:
            return f"no usable answer: {type(error).__name__}"
        line = order_line(event, decision)
        if line is None:
            return str(decision)
        with in_trace_of(event.traceparent):  # the order book's call is in the event's trace, with its turn
            applied = self._order_book.add_line(line)
        return f"{decision} -> {applied}"


def order_line(event: CloudEvent, decision: Decision) -> OrderLine | None:
    """The line a decision makes, by the event's kind. A spoken command makes none yet: that comes in slice 2."""
    if event.type == zalo.ORDER_MESSAGE_V1:
        return zalo_lines.order_line(event, decision)
    return None

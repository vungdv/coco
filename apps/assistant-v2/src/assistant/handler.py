"""What the Assistant does with one event from the queue: it asks the agent for a decision, and says what to print.
Applying the decision to the order book comes here too (docs/specs/order-assistant/2.design-assistant-v2-order-book.md),
so the command line keeps only the loop, the ack and the wiring."""

from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from assistant.event import CloudEvent
from assistant.turn import run_turn


class EventHandler:
    """Handles one event at a time, with the model it is given."""

    def __init__(self, model: Model) -> None:
        self._model = model

    def handle(self, event: CloudEvent) -> str:
        """The line to print for one event: its decision, or why there is none. Raises on any other failure, such as a
        model that cannot be asked: the event must then stay in the queue.

        The model gives the same answer to the same event, so an event it cannot answer would come back and stop every
        later run: it gets a line like any other, and the command line removes it."""
        try:
            return str(run_turn(self._model, event))
        # The errors the evals grade "no usable answer": an answer that is no decision, or an event of a type the agent
        # does not read. Only the kind is printed, never the message: it may quote the customer's words (Q-SEC-4).
        except (UnexpectedModelBehavior, ValueError) as error:
            return f"no usable answer: {type(error).__name__}"

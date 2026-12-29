"""One LLM turn: one event in, one decision out. For a Zalo message with a customer, the turn also reads the customer's
open orders, which the model is shown (docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 4)."""

from opentelemetry import trace
from opentelemetry.trace import StatusCode
from pydantic_ai import Agent
from pydantic_ai.models import Model

from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.order_book import OrderBook
from assistant.question import MakeQuestion
from assistant.telemetry.scores import scored


def run_turn(model: Model, question: MakeQuestion, event: CloudEvent, order_book: OrderBook) -> Decision:
    """Ask the model the question of the event's kind, with the guard before and after it. Raises when the event cannot
    be read, the order book cannot answer, or the model's answer cannot be used. The turn's span and its score join the
    trace that is current: the worker makes that the event's."""
    decided = _decide(model, question, event, order_book)
    if isinstance(decided, Exception):
        raise decided
    return decided


@scored
def _decide(model: Model, question: MakeQuestion, event: CloudEvent, order_book: OrderBook) -> Decision | Exception:
    """The turn, in the span Pydantic Evals opens and scores. An error is returned, not raised: that span would record
    its message and chained stack trace, which can quote the words through a validation error (Q-SEC-4). So the error
    is recorded here with its type only, as Pydantic AI does for its own spans.

    A workaround, approved on 2026-12-22. Raise again, and drop this, once Pydantic Evals records only the type."""
    try:
        return _ask(model, question, event, order_book)
    except Exception as error:
        span = trace.get_current_span()
        span.add_event("exception", {"exception.type": f"{type(error).__module__}.{type(error).__qualname__}"})
        span.set_status(StatusCode.ERROR)
        return error


def _ask(model: Model, question: MakeQuestion, event: CloudEvent, order_book: OrderBook) -> Decision:
    asked = question(event)

    if stopped := asked.guard.before(event):
        return stopped
    instructions, user_message = asked.prompts(order_book)  # inside the turn's span, so the trace shows the read

    # The agent is the LLM with its prompts and the form of its answer. It runs one turn for one event.
    agent = Agent(model, name="order_assistant", output_type=asked.answer, instructions=instructions, retries=0)
    return asked.guard.after(event, agent.run_sync(user_message, model_settings={"temperature": 0}).output)

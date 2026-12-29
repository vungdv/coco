"""What the model is asked about a customer's message."""

from pydantic_ai import NativeOutput
from pydantic_ai.profiles import DEFAULT_PROMPTED_OUTPUT_TEMPLATE

from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.order_book import OrderBook
from assistant.preorder import guard, open_orders, prompt, text_and_day
from assistant.preorder.answers import ignore_message, record_order
from assistant.question import Question


def question(event: CloudEvent) -> Question:
    """Raises ValueError for a message the agent cannot read."""
    text_and_day(event)  # an event the agent cannot read fails here, before the guard
    # Ollama holds the answer to the schema as it is written, so a reason or an op outside the lists cannot come out. It
    # does not show the model the schema: the template puts it in the instructions.
    answer: NativeOutput[Decision] = NativeOutput(
        [record_order, ignore_message], template=DEFAULT_PROMPTED_OUTPUT_TEMPLATE
    )
    return Question(guard, answer, lambda order_book: _prompts(event, order_book))


def _prompts(event: CloudEvent, order_book: OrderBook) -> tuple[str, str]:
    orders = open_orders.load(event, order_book)
    return prompt.system_prompt(event, orders), prompt.user_prompt(event, orders)

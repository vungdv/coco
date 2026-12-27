"""One LLM turn: one event in, one decision out. For a Zalo message with a customer, the turn also reads the customer's
open orders, which the model is shown (docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 4)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from opentelemetry import trace
from opentelemetry.trace import StatusCode
from pydantic_ai import Agent, NativeOutput
from pydantic_ai.models import Model
from pydantic_ai.output import OutputSpec
from pydantic_ai.profiles import DEFAULT_PROMPTED_OUTPUT_TEMPLATE

from assistant import preorder, voice
from assistant.decision import Blocked, Decision, IgnoreMessage
from assistant.event import CloudEvent
from assistant.order_book import OrderBook
from assistant.preorder import guard as preorder_guard
from assistant.preorder import open_orders
from assistant.preorder import prompt as preorder_prompt
from assistant.preorder.answers import ignore_message, record_order
from assistant.telemetry.propagation import in_trace_of
from assistant.telemetry.scores import scored
from assistant.voice import guard as voice_guard
from assistant.voice import prompt as voice_prompt
from assistant.voice.answers import voice_answer


class Guard(Protocol):
    """The guard of one type of event: plain code that decides whether an action is allowed
    (docs/architecture/agent-evals.md, "Layer 1"). Each type of event has its own, in its own package.

    It runs twice for each event: before the model is asked, and on the model's answer. It never asks a model and never
    guesses: what the words do not plainly say is blocked. The rules are those of the current assistant (docs/specs:
    preorder stories 3 and 4, voice-commands story 3)."""

    def before(self, event: CloudEvent) -> Blocked | IgnoreMessage | None:
        """Why the model must not be asked about this event, or None. `Blocked` becomes a note for staff;
        `IgnoreMessage` changes nothing at all."""
        ...

    def after(self, event: CloudEvent, decision: Decision) -> Decision:
        """The decision that may be carried out: the model's, corrected where the words are plain, or `Blocked`."""
        ...


@dataclass(frozen=True)
class Question:
    """What the model is asked about an event, and the guard around it. Each type of event has its own."""

    guard: Guard
    answer: OutputSpec[Decision]
    prompts: Callable[[OrderBook], tuple[str, str]]
    """The instructions and the user message. For a Zalo message it reads the customer's open orders, so the turn asks
    for them only once the guard lets the message through."""


def question(event: CloudEvent) -> Question:
    """What the model is asked about an event. Reads nothing yet. Raises ValueError for an event the agent cannot
    read."""
    match event.type:
        case preorder.ZALO_MESSAGE_V1:
            preorder.text_and_day(event)  # an event the agent cannot read fails here, before the guard
            # Ollama holds the answer to the schema as it is written, so a reason or an op outside the lists cannot
            # come out. It does not show the model the schema: the template puts it in the instructions.
            answer: NativeOutput[Decision] = NativeOutput(
                [record_order, ignore_message], template=DEFAULT_PROMPTED_OUTPUT_TEMPLATE
            )
            return Question(preorder_guard, answer, lambda order_book: _preorder_prompts(event, order_book))
        case voice.COMMAND_V1:
            prompts = voice_prompt.SYSTEM_PROMPT, voice_prompt.user_prompt(event)  # spoken commands load nothing
            return Question(voice_guard, NativeOutput(voice_answer), lambda _: prompts)
        case _:
            raise ValueError(f"the agent does not read {event.type} events")


def _preorder_prompts(event: CloudEvent, order_book: OrderBook) -> tuple[str, str]:
    orders = open_orders.load(event, order_book)
    return preorder_prompt.system_prompt(event, orders), preorder_prompt.user_prompt(event, orders)


def run_turn(model: Model, event: CloudEvent, order_book: OrderBook) -> Decision:
    """Ask the model about one event, with the guard before and after it. Raises when the event cannot be read, the
    order book cannot answer, or the model's answer cannot be used."""
    # The turn joins the event's trace, which started where the event was made, so its score is there too.
    with in_trace_of(event.traceparent):
        decided = _decide(model, event, order_book)
    if isinstance(decided, Exception):
        raise decided
    return decided


@scored
def _decide(model: Model, event: CloudEvent, order_book: OrderBook) -> Decision | Exception:
    """The turn, in the span Pydantic Evals opens and scores. An error is returned, not raised: that span would record
    its message and chained stack trace, which can quote the words through a validation error (Q-SEC-4). So the error
    is recorded here with its type only, as Pydantic AI does for its own spans.

    A workaround, approved on 2026-12-22. Raise again, and drop this, once Pydantic Evals records only the type."""
    try:
        return _ask(model, event, order_book)
    except Exception as error:
        span = trace.get_current_span()
        span.add_event("exception", {"exception.type": f"{type(error).__module__}.{type(error).__qualname__}"})
        span.set_status(StatusCode.ERROR)
        return error


def _ask(model: Model, event: CloudEvent, order_book: OrderBook) -> Decision:
    asked = question(event)

    if stopped := asked.guard.before(event):
        return stopped
    instructions, user_message = asked.prompts(order_book)  # inside the turn's span, so the trace shows the read

    # The agent is the LLM with its prompts and the form of its answer. It runs one turn for one event.
    agent = Agent(model, name="order_assistant", output_type=asked.answer, instructions=instructions, retries=0)
    return asked.guard.after(event, agent.run_sync(user_message, model_settings={"temperature": 0}).output)

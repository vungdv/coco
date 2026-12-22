from pathlib import Path

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant.event import CloudEvent
from assistant.handler import EventHandler
from assistant.voice import COMMAND_V1
from assistant.zalo import ORDER_MESSAGE_V1
from tests.fake_event_queue import events_of
from tests.zalo_answer import zalo_answer

SAMPLE = Path(__file__).resolve().parent / "data" / "input.jsonl"
EVENTS = [CloudEvent.model_validate(e) for e in events_of(SAMPLE)]
SPOKEN = next(e for e in EVENTS if e.type == COMMAND_V1)
ZALO = next(e for e in EVENTS if e.type == ORDER_MESSAGE_V1 and e.data.get("text", "").strip())


def handler_answering(part: TextPart) -> EventHandler:
    """A handler whose model gives this answer to every event."""
    return EventHandler(FunctionModel(lambda messages, info: ModelResponse(parts=[part])))


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_spoken_command_gets_the_line_of_its_decision() -> None:
    """Given a spoken command the model reads as a command, when it is handled, then the line is that decision: protects
    the command line from printing something other than what the agent decided."""
    handler = handler_answering(TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}'))

    assert handler.handle(SPOKEN) == "kitchen_command: customer='Mai' op=total qty=4"


def test_a_zalo_message_gets_the_line_of_its_decision() -> None:
    """Given a Zalo message the model reads as an order, when it is handled, then the line is the decision as the guard
    left it: protects against a handler that skips the guard around the model."""
    handler = handler_answering(zalo_answer("record_order", op="add", qty=2, date=None))

    assert handler.handle(ZALO).startswith("record_order: op=add qty=2 ")


# --- error conditions -------------------------------------------------------------------------------------------------


def test_an_answer_that_is_no_decision_gets_no_usable_answer() -> None:
    """Given a model that answers in plain text instead of in the JSON schema, when a Zalo message is handled, then the
    line is "no usable answer" with the kind of error only: protects the queue from an event the model never answers,
    and the customer's words from the printed line (Q-SEC-4)."""
    handler = handler_answering(TextPart("Dạ em ghi rồi ạ"))

    assert handler.handle(ZALO) == "no usable answer: UnexpectedModelBehavior"


def test_an_event_of_a_type_the_agent_does_not_read_gets_no_usable_answer() -> None:
    """Given an event of an unknown type, when it is handled, then the line is "no usable answer": protects the inbox
    from an event that would stop every later run."""
    unknown = SPOKEN.model_copy(update={"type": "intake.fax.page.v1"})

    assert handler_answering(TextPart("{}")).handle(unknown) == "no usable answer: ValueError"


def test_a_model_that_cannot_be_asked_raises() -> None:
    """Given a model that cannot be asked (for real, Ollama is down), when an event is handled, then the error is
    raised, not turned into a line: protects a chef's command from being removed from the queue during an outage."""

    def fail(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("the model is down")

    with pytest.raises(RuntimeError, match="the model is down"):
        EventHandler(FunctionModel(fail)).handle(SPOKEN)

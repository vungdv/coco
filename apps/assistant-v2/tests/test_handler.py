from pathlib import Path

import pytest
from opentelemetry import trace
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant.event import CloudEvent
from assistant.handler import EventHandler
from assistant.order_book import AppliedLine, OrderLine
from assistant.voice import COMMAND_V1
from assistant.zalo import ORDER_MESSAGE_V1
from tests.fake_event_queue import events_of
from tests.fake_order_book import FakeOrderBook
from tests.zalo_answer import zalo_answer

SAMPLE = Path(__file__).resolve().parent / "data" / "input.jsonl"
EVENTS = [CloudEvent.model_validate(e) for e in events_of(SAMPLE)]
SPOKEN = next(e for e in EVENTS if e.type == COMMAND_V1)
ZALO = next(e for e in EVENTS if e.type == ORDER_MESSAGE_V1 and e.data.get("text", "").strip())
OTHER_CHAT = ZALO.model_copy(update={"data": ZALO.data | {"chat": {"kind": "group", "name": "Chợ quê"}}})
ADD_2 = zalo_answer("record_order", op="add", qty=2, date=None)
COMMAND = TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')


def handler_answering(part: TextPart, order_book: object | None = None) -> EventHandler:
    """A handler whose model gives this answer to every event, with a fake order book unless one is given."""
    model = FunctionModel(lambda messages, info: ModelResponse(parts=[part]))
    return EventHandler(model, order_book or FakeOrderBook())  # type: ignore[arg-type]


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_zalo_order_is_added_to_the_order_book_and_both_are_printed() -> None:
    """Given a Zalo message the model reads as an order, when it is handled, then its line is added to the order book
    and the printed line says what was decided and what the order book did: protects against a decision that is shown
    but never saved."""
    book = FakeOrderBook()

    printed = handler_answering(ADD_2, book).handle(ZALO)

    assert [(line.external_id, line.op, line.quantity) for line in book.lines] == [(ZALO.id, "add", 2)]
    assert printed == (
        "record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False"
        " -> stored: date=2026-12-22 total=2 op=add"
    )


def test_a_message_from_another_chat_changes_nothing_in_the_order_book() -> None:
    """Given a message from a chat the kitchen takes no orders in, when it is handled, then no line is added and only
    the decision is printed: protects the order book from a market's price list."""
    book = FakeOrderBook()

    assert handler_answering(ADD_2, book).handle(OTHER_CHAT) == "ignore_message: reason=other chat"
    assert book.lines == []


def test_a_spoken_command_is_printed_and_adds_no_line_yet() -> None:
    """Given a spoken command the model reads as a command, when it is handled, then the decision is printed and no line
    is added, as spoken commands are applied only from slice 2: protects a chef's command from a line made by the Zalo
    rules."""
    book = FakeOrderBook()

    assert handler_answering(COMMAND, book).handle(SPOKEN) == "kitchen_command: customer='Mai' op=total qty=4"
    assert book.lines == []


def test_the_order_book_is_called_in_the_events_trace() -> None:
    """Given an event with a trace, when its line is added, then the order book is called while that trace is current:
    protects against a call to the order book that cannot be found from the event."""

    class Recording(FakeOrderBook):
        trace_id = 0

        def add_line(self, line: OrderLine) -> AppliedLine:
            self.trace_id = trace.get_current_span().get_span_context().trace_id
            return super().add_line(line)

    book = Recording()

    handler_answering(ADD_2, book).handle(ZALO)

    assert f"{book.trace_id:032x}" == ZALO.traceparent.split("-")[1]  # type: ignore[union-attr]


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_a_message_handled_again_is_a_replay() -> None:
    """Given a Zalo message whose line is already stored, when it is handled again, then the order book has one line
    and says it is a replay (preorder 6.1): protects against a message read again after a restart counting twice."""
    book = FakeOrderBook()
    handler = handler_answering(ADD_2, book)
    handler.handle(ZALO)

    assert handler.handle(ZALO).endswith(" -> replay: date=2026-12-22 total=2 op=add")
    assert len(book.lines) == 1


# --- error conditions -------------------------------------------------------------------------------------------------


def test_an_answer_that_is_no_decision_gets_no_usable_answer() -> None:
    """Given a model that answers in plain text instead of in the JSON schema, when a Zalo message is handled, then the
    line is "no usable answer" with the kind of error only, and nothing is added: protects the queue from an event the
    model never answers, and the customer's words from the printed line (Q-SEC-4)."""
    book = FakeOrderBook()

    printed = handler_answering(TextPart("Dạ em ghi rồi ạ"), book).handle(ZALO)

    assert printed == "no usable answer: UnexpectedModelBehavior"
    assert book.lines == []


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
        EventHandler(FunctionModel(fail), FakeOrderBook()).handle(SPOKEN)


def test_an_order_book_that_refuses_the_line_raises() -> None:
    """Given an order book that fails (for real, the Order API answers 500), when a Zalo order is handled, then the
    error is raised: protects the order from being removed from the queue before it is saved."""

    class Down(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            raise RuntimeError("order book: HTTP 500")

    with pytest.raises(RuntimeError, match="HTTP 500"):
        handler_answering(ADD_2, Down()).handle(ZALO)


def test_a_line_the_order_book_did_not_apply_is_printed_as_such() -> None:
    """Given the order book answers that a line was not applied, when it is handled, then the printed line says so:
    protects against a change shown as saved when it was not."""

    class NothingOpen(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            return AppliedLine("not applied")

    assert handler_answering(ADD_2, NothingOpen()).handle(ZALO).endswith(" -> not applied")

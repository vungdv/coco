from datetime import datetime
from typing import Literal

import pytest

from assistant.decision import IgnoreMessage, RecordOrder
from assistant.event import CloudEvent
from assistant.order_book import AppliedLine, OrderLine
from assistant.zalo import ORDER_MESSAGE_V1
from assistant.zalo.handler import ZaloHandler
from tests.fake_order_book import FakeOrderBook

KITCHEN = {"kind": "group", "name": "Cơm Phương Bắc 😍0962832752"}
EVENT = CloudEvent(
    specversion="1.0",
    id="g1/m1",
    source="/channels/zalo/g1",
    type=ORDER_MESSAGE_V1,
    time=datetime.fromisoformat("2026-12-21T09:30:00+07:00"),
    subject="zalo:42",
    data={"text": "mai cho chị 2 phần", "sender": "Mai", "is_self": False, "chat": KITCHEN},
)
ADD_2 = RecordOrder("add", 2)


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_an_order_is_saved_and_what_the_order_book_did_is_said() -> None:
    """Given a Zalo message decided as an add of 2, when it is handled, then its line is added to the order book and
    what the order book did is returned: protects against a decision that is shown but never saved."""
    book = FakeOrderBook()

    done = ZaloHandler(book).handle(EVENT, ADD_2)

    assert [(line.external_id, line.op, line.quantity) for line in book.lines] == [("g1/m1", "add", 2)]
    assert done == "stored: date=2026-12-21 total=2 op=add"


def test_a_message_from_another_chat_changes_nothing_in_the_order_book() -> None:
    """Given a message ignored because it comes from a chat the kitchen takes no orders in, when it is handled, then no
    line is added and nothing is said to be done: protects the order book from a market's price list."""
    book = FakeOrderBook()

    assert ZaloHandler(book).handle(EVENT, IgnoreMessage("other chat")) is None
    assert book.lines == []


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_a_message_handled_again_is_a_replay() -> None:
    """Given a Zalo message whose line is already stored, when it is handled again, then the order book has one line
    and says it is a replay (preorder 6.1): protects against a message read again after a restart counting twice."""
    book = FakeOrderBook()
    handler = ZaloHandler(book)
    handler.handle(EVENT, ADD_2)

    assert handler.handle(EVENT, ADD_2) == "replay: date=2026-12-21 total=2 op=add"
    assert len(book.lines) == 1


@pytest.mark.parametrize("result", ["not applied", "conflict"])
def test_a_line_the_order_book_did_not_store_is_said_so(result: Literal["not applied", "conflict"]) -> None:
    """Given the order book answers that a line was not applied, or is a conflict (preorder 6.7), when it is handled,
    then that is what is said and nothing is raised: protects against a change shown as saved when it was not, and the
    queue from a message that would stop every run."""

    class NotStoring(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            return AppliedLine(result)

    assert ZaloHandler(NotStoring()).handle(EVENT, ADD_2) == result


# --- error conditions -------------------------------------------------------------------------------------------------


def test_an_order_book_that_refuses_the_line_raises() -> None:
    """Given an order book that fails (for real, the Order API answers 500), when a Zalo order is handled, then the
    error is raised: protects the order from being removed from the queue before it is saved."""

    class Down(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            raise RuntimeError("order book: HTTP 500")

    with pytest.raises(RuntimeError, match="HTTP 500"):
        ZaloHandler(Down()).handle(EVENT, ADD_2)

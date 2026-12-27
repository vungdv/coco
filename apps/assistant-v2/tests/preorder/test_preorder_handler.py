from datetime import date, datetime
from typing import Literal

import pytest

from assistant.decision import Blocked, Decision, IgnoreMessage, RecordOrder
from assistant.event import CloudEvent
from assistant.handled import Handled
from assistant.order_book import AppliedLine, OrderLine
from assistant.preorder import ZALO_MESSAGE_V1
from assistant.preorder.handler import PreorderHandler
from tests.fake_order_book import FakeOrderBook

KITCHEN = {"kind": "group", "name": "Cơm Phương Bắc 😍0962832752"}
EVENT = CloudEvent(
    specversion="1.0",
    id="g1/m1",
    source="/channels/zalo/g1",
    type=ZALO_MESSAGE_V1,
    time=datetime.fromisoformat("2026-12-21T09:30:00+07:00"),
    subject="zalo:42",
    data={"text": "mai cho chị 2 phần", "sender": "Mai", "is_self": False, "chat": KITCHEN},
)
ADD_2 = RecordOrder("add", 2)


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_an_order_is_saved_and_what_the_order_book_did_is_said() -> None:
    """Given a Zalo message decided as an add of 2, when it is handled, then its line is added to the order book and
    what the order book did is returned: protects against a decision that is logged but never saved."""
    book = FakeOrderBook()

    done = PreorderHandler(book).handle(EVENT, ADD_2)

    assert [(line.external_id, line.op, line.quantity) for line in book.lines] == [("g1/m1", "add", 2)]
    assert (done.status, done.reason) == ("done", None)
    assert done.applied and (done.applied.result, done.applied.total, done.applied.op) == ("stored", 2, "add")


@pytest.mark.parametrize("reason", ["other chat", "no sender"])
def test_a_message_the_guard_ignored_is_skipped(reason: Literal["other chat", "no sender"]) -> None:
    """Given a message from a chat the kitchen takes no orders in, or with no sender name, when it is handled, then no
    line is added and it is said to be skipped, and why (order-intake 2.2): protects the order book from a market's
    price list, and the owner from an order that is lost without a trace."""
    book = FakeOrderBook()

    assert PreorderHandler(book).handle(EVENT, IgnoreMessage(reason)) == Handled("skipped", reason)
    assert book.lines == []


@pytest.mark.parametrize(
    ("decision", "reason"),
    [
        (IgnoreMessage("thanks"), "thanks"),
        (Blocked("past day"), "past day"),
        (RecordOrder("add", 2, multiple_orders=True), "several orders"),
        (RecordOrder("cancel"), "no open order"),
        (RecordOrder("note"), None),
    ],
)
def test_a_message_saved_as_a_note_says_why(decision: Decision, reason: str | None) -> None:
    """Given a decision that makes a note, when it is handled, then the reason is a fixed label, and a wish about the
    meal has none (preorder 2.6): protects the owner from a note nobody can explain."""
    done = PreorderHandler(FakeOrderBook()).handle(EVENT, decision)

    assert done.applied and done.applied.op == "note"
    assert (done.status, done.reason) == ("done", reason)


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_a_message_handled_again_is_a_replay() -> None:
    """Given a Zalo message whose line is already stored, when it is handled again, then the order book has one line
    and says it is a replay (preorder 6.1): protects against a message read again after a restart counting twice."""
    book = FakeOrderBook()
    handler = PreorderHandler(book)
    handler.handle(EVENT, ADD_2)

    again = handler.handle(EVENT, ADD_2)

    assert again.status == "done" and again.applied and again.applied.result == "replay"
    assert len(book.lines) == 1


def test_a_message_with_no_words_is_not_an_order() -> None:
    """Given a message of spaces, when it is handled, then no line is added and it is said to be no order (preorder
    2.6): protects against a message that is gone from the queue and explained nowhere."""
    book = FakeOrderBook()
    blank = EVENT.model_copy(update={"data": EVENT.data | {"text": "  "}})

    assert PreorderHandler(book).handle(blank, IgnoreMessage("chat")) == Handled("not_an_order", "no words")
    assert book.lines == []


def test_a_change_of_the_shops_own_with_no_sender_id_is_a_note_that_says_so() -> None:
    """Given the shop's own cancel with no sender id, and an open order under its name, when it is handled, then it is a
    note and says why (preorder 5.5): protects the owner from a cancel that seems lost."""
    book = FakeOrderBook(totals={("mai", date(2026, 12, 21)): 3})
    own = EVENT.model_copy(update={"subject": None, "data": EVENT.data | {"is_self": True}})

    done = PreorderHandler(book).handle(own, RecordOrder("cancel"))

    assert (done.status, done.reason) == ("done", "no sender id")


def test_a_message_with_no_usable_answer_is_failed() -> None:
    """Given a model answer that is no decision, when the handler is told, then the message is said to have failed
    (order-intake 2.2): protects the owner from an order that no line and no log shows."""
    assert PreorderHandler(FakeOrderBook()).no_answer(EVENT) == Handled("failed", "no usable answer")


@pytest.mark.parametrize(("result", "reason"), [("not applied", "no open order"), ("conflict", "conflict")])
def test_a_line_the_order_book_did_not_store_is_said_so(
    result: Literal["not applied", "conflict"], reason: str
) -> None:
    """Given the order book answers that a line was not applied, or is a conflict (preorder 6.7), when it is handled,
    then that is what is said and nothing is raised: protects against a change shown as saved when it was not, and the
    queue from a message that would stop every run."""

    class NotStoring(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            return AppliedLine(result)

    done = PreorderHandler(NotStoring()).handle(EVENT, ADD_2)

    assert (done.status, done.reason) == ("not_applied", reason)


# --- error conditions -------------------------------------------------------------------------------------------------


def test_an_order_book_that_refuses_the_line_raises() -> None:
    """Given an order book that fails (for real, the Order API answers 500), when a Zalo order is handled, then the
    error is raised: protects the order from being removed from the queue before it is saved."""

    class Down(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            raise RuntimeError("order book: HTTP 500")

    with pytest.raises(RuntimeError, match="HTTP 500"):
        PreorderHandler(Down()).handle(EVENT, ADD_2)

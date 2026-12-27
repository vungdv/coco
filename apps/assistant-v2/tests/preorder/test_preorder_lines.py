"""Each row of the design's table of pre-order decisions and their lines
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.2), named by the preorder criterion it meets."""

from datetime import date, datetime

import pytest

from assistant.decision import Blocked, Decision, IgnoreMessage, KitchenCommand, RecordOrder
from assistant.event import CloudEvent
from assistant.order_book import OrderLine
from assistant.preorder import ZALO_MESSAGE_V1
from assistant.preorder.lines import order_line

MONDAY = datetime.fromisoformat("2026-11-23T09:15:00+07:00")
WRITTEN = date(2026, 11, 23)
TUESDAY = date(2026, 11, 24)
KITCHEN = {"kind": "group", "name": "Cơm Phương Bắc 😍0962832752"}


def message(text: str = "mai 2 phần", *, own: bool = False, subject: str | None = "zalo:42") -> CloudEvent:
    """A message in the kitchen's group, from customer Mai unless `own` says it is the shop's own account."""
    data = {"text": text, "sender": " Mai ", "is_self": own, "chat": KITCHEN}
    return CloudEvent(
        specversion="1.0", id="g1/m1", source="/channels/zalo/g1", type=ZALO_MESSAGE_V1, time=MONDAY, subject=subject,
        data=data,
    )  # fmt: skip


def line(event: CloudEvent, decision: Decision) -> OrderLine:
    found = order_line(event, decision)
    assert found is not None
    return found


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_an_order_is_an_add_with_every_field_of_the_message() -> None:
    """Given a customer's "mai 2 phần" read as an add of 2 for Tuesday, when it becomes a line, then it adds 2 to Mai's
    order on Tuesday, keyed by the message, with her id, her name, the words and when she wrote them (preorder 2.1,
    2.3, 4.1, 5.1, 5.4, 6.1): protects against an order saved for the wrong customer, day or time, or saved twice."""
    assert order_line(message(), RecordOrder("add", 2, TUESDAY)) == OrderLine(
        source="zalo",
        external_id="g1/m1",
        op="add",
        customer_name="Mai",
        delivery_date=TUESDAY,
        placed_at=MONDAY,
        message="mai 2 phần",
        quantity=2,
        customer_id="zalo:42",
    )


def test_an_order_with_no_day_is_for_the_day_it_was_written() -> None:
    """Given an add with no day, when it becomes a line, then it is for the day the message was written (preorder 3.1,
    3.2): protects against a line with no day, which the order book refuses."""
    assert line(message("2 phần"), RecordOrder("add", 2)).delivery_date == WRITTEN


@pytest.mark.parametrize("op", ["reduce", "set"])
def test_a_customers_change_is_saved_as_a_note_when_no_order_is_open(op: str) -> None:
    """Given a customer's reduce or set, when it becomes a line, then it carries the number and asks the order book to
    save a note if no order is open (preorder 4.2, 4.3, 4.9): protects against a change that reaches nobody."""
    found = line(message("mai còn 1 phần"), RecordOrder(op, 1, TUESDAY))  # type: ignore[arg-type]

    assert (found.op, found.quantity, found.on_no_open_order, found.note_opens_order) == (op, 1, "note", False)


def test_a_set_to_0_is_a_cancel() -> None:
    """Given a set to 0, when it becomes a line, then it is a cancel with no number (preorder 4.11): protects against a
    set of 0, which reads as an order of 0 portions instead of a cancelled one."""
    found = line(message("mai còn 0 phần"), RecordOrder("set", 0, TUESDAY))

    assert (found.op, found.quantity, found.on_no_open_order) == ("cancel", None, "note")


def test_a_cancel_from_a_customer_is_saved_as_a_note_when_no_order_is_open() -> None:
    """Given a customer's cancel, when it becomes a line, then it is a cancel that becomes a note if no order is open
    (preorder 4.4, 4.9): protects against a cancel the kitchen never sees."""
    found = line(message("mai hủy nhé"), RecordOrder("cancel", None, TUESDAY))

    assert (found.op, found.quantity, found.on_no_open_order) == ("cancel", None, "note")


def test_a_wish_about_the_meal_is_a_note_that_opens_the_order() -> None:
    """Given "nhớ để ít cơm nhé" read as a note, when it becomes a line, then it is a note with no number that opens
    the order if none is open (preorder 4.10, 2.6): protects against a wish that changes the portions or is lost."""
    found = line(message("nhớ để ít cơm nhé"), RecordOrder("note"))

    assert (found.op, found.quantity, found.note_opens_order, found.delivery_date) == ("note", None, True, WRITTEN)


def test_several_orders_in_one_message_are_a_note_for_staff() -> None:
    """Given a message with orders for several people, when it becomes a line, then it is a note on the day named, for
    staff to split (preorder 2.6): protects against one customer's order holding everyone's portions."""
    found = line(message("mai Hạnh 1, Bình 2"), RecordOrder("add", 3, TUESDAY, multiple_orders=True))

    assert (found.op, found.quantity, found.note_opens_order, found.delivery_date) == ("note", None, True, TUESDAY)


def test_a_blocked_message_is_a_note_on_the_day_the_guard_kept() -> None:
    """Given a message the guard blocked with a day it named, when it becomes a line, then it is a note on that day
    (preorder 2.6, 3.3 to 3.5): protects against a message no order may come from being lost to the kitchen."""
    found = line(message("hôm qua 2 phần"), Blocked("injection", TUESDAY))

    assert (found.op, found.note_opens_order, found.delivery_date) == ("note", True, TUESDAY)


def test_a_blocked_message_with_no_day_is_a_note_on_the_day_it_was_written() -> None:
    """Given a message blocked for a past day, which keeps no day, when it becomes a line, then it is a note on the day
    the message was written (preorder 3.3): protects against a note with no day, which the order book refuses."""
    assert line(message("hôm qua 2 phần"), Blocked("past day")).delivery_date == WRITTEN


def test_an_ignored_message_is_a_note_that_opens_the_order() -> None:
    """Given "cảm ơn chị" ignored as thanks, when it becomes a line, then it is a note that opens the order (preorder
    2.4, 2.6): protects against a customer's message the kitchen never sees."""
    found = line(message("cảm ơn chị"), IgnoreMessage("thanks"))

    assert (found.op, found.quantity, found.note_opens_order, found.delivery_date) == ("note", None, True, WRITTEN)


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_a_message_from_another_chat_makes_no_line() -> None:
    """Given a message the guard ignored because it comes from a chat the kitchen takes no orders in, when it becomes a
    line, then there is none: protects the order book from a market's price list."""
    assert order_line(message("bắp cải 20k/kg"), IgnoreMessage("other chat")) is None


def test_a_message_with_no_sender_name_makes_no_line() -> None:
    """Given a message the guard ignored because it has no sender name, when it becomes a line, then there is none
    (preorder 5.3): protects the run from a line with no customer name, which the order book refuses every time."""
    assert order_line(message(), IgnoreMessage("no sender")) is None


@pytest.mark.parametrize("decision", [IgnoreMessage("chat"), RecordOrder("note"), Blocked("injection")])
def test_a_note_with_no_words_makes_no_line(decision: Decision) -> None:
    """Given a blank message that would be a note, when it becomes a line, then there is none (preorder 2.6): protects
    the run from a note the order book refuses, which would stop it."""
    assert order_line(message("  "), decision) is None


def test_a_long_message_is_cut_at_the_order_books_limit() -> None:
    """Given a message longer than the order book takes, when it becomes a line, then its words are cut at 2,000
    characters (preorder 2.3): protects against a line the order book refuses."""
    assert line(message("2 phần " + "x" * 3000), RecordOrder("add", 2)).message == ("2 phần " + "x" * 3000)[:2000]


def test_a_long_message_with_emoji_is_cut_at_the_limit_as_the_order_book_counts_it() -> None:
    """Given a long message full of emoji, when it becomes a line, then its words are at most 2,000 long as the Order
    API counts them, where an emoji counts as two, and no emoji is cut in half (preorder 2.3): protects the Zalo inbox
    from a line the order book refuses every time, which would stop every later run."""
    words = line(message("2 phần 😍" * 600), RecordOrder("add", 2)).message

    assert len(words.encode("utf-16-le")) // 2 == 2000
    assert ("2 phần 😍" * 600).startswith(words)


def test_a_cut_that_would_split_an_emoji_leaves_it_out() -> None:
    """Given a message whose 2,000th unit, as the Order API counts it, is the first half of an emoji, when it becomes a
    line, then the emoji is left out whole: protects against words that are no longer valid text."""
    words = line(message("x" * 1999 + "😍" + "x"), RecordOrder("add", 2)).message

    assert words == "x" * 1999


def test_a_message_with_no_sender_id_is_kept_by_the_name() -> None:
    """Given a customer's message with no readable Zalo id, when it becomes a line, then it carries no customer id, so
    the order book keys the customer by name (preorder 5.6): protects against a message that is dropped."""
    assert line(message(subject=None), RecordOrder("add", 2)).customer_id is None


def test_the_shops_own_message_never_opens_an_order() -> None:
    """Given the shop's own messages, when they become lines, then a note opens no order and a change has no fallback
    (preorder 5.5): protects against orders made for the shop out of its own chat."""
    own = message(own=True, subject=None)

    assert line(own, IgnoreMessage("chat")).note_opens_order is False
    assert line(own, RecordOrder("add", 2)).op == "add"


@pytest.mark.parametrize("op", ["reduce", "set", "cancel"])
def test_the_shops_own_change_with_no_sender_id_is_a_note(op: str) -> None:
    """Given the shop's own reduce, set or cancel with no sender id, when it becomes a line, then it is a note that
    opens no order (preorder 5.5): protects a customer's order from a change that no sender id guards."""
    found = line(message(own=True, subject=None), RecordOrder(op, 1, TUESDAY))  # type: ignore[arg-type]

    assert (found.op, found.quantity, found.note_opens_order, found.on_no_open_order) == ("note", None, False, None)
    assert found.delivery_date == TUESDAY


def test_the_shops_own_change_with_a_sender_id_has_no_fallback() -> None:
    """Given the shop's own change on a known customer, when it becomes a line, then it has no fallback, so the order
    book answers "no open order" if none is open (preorder 4.9, 5.5): protects against an order opened by the shop."""
    found = line(message(own=True), RecordOrder("reduce", 1, TUESDAY))

    assert (found.op, found.on_no_open_order) == ("reduce", None)


# --- error conditions -------------------------------------------------------------------------------------------------


def test_a_decision_about_a_spoken_command_is_refused() -> None:
    """Given a decision only a spoken command can get, when it is made a pre-order line, then it raises: protects
    against a line made from the wrong kind of decision."""
    with pytest.raises(ValueError, match="KitchenCommand"):
        order_line(message(), KitchenCommand("Mai", "add", 1))

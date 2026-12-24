from datetime import date, datetime

import pytest

from assistant.decision import Blocked, Decision, IgnoreMessage, KitchenCommand, NotACommand
from assistant.order_book import OrderLine
from assistant.voice.command import read_command
from assistant.voice.lines import order_line
from assistant.voice.outcome import Failed
from tests.voice.spoken_command import spoken_command


def line_of(decision: Decision, words: str = "Lê Hương 4 suất") -> OrderLine:
    line = order_line(read_command(spoken_command(words)), decision)
    assert isinstance(line, OrderLine)
    return line


def failure_of(decision: Decision) -> Failed:
    failed = order_line(read_command(spoken_command()), decision)
    assert isinstance(failed, Failed)
    return failed


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_number_for_a_customer_of_the_day_sets_their_total() -> None:
    """Given a customer with an order, when the chef says a number for part of their name, then the line sets the total
    of that customer's order on the day on the screen, under the name stored on it, and opens one if none is open
    (voice-commands 2.1, 3.1, 3.2, 3.12, 4.1): protects against a second order under the spoken name."""
    assert line_of(KitchenCommand("lê hương", "total", 4)) == OrderLine(
        source="voice",
        external_id="c1",
        op="set",
        quantity=4,
        customer_name="Lê Hương",
        customer_id="zalo:1",
        delivery_date=date(2026, 12, 21),
        placed_at=datetime.fromisoformat("2026-12-21T09:30:00+07:00"),
        message="Lê Hương 4 suất",
        on_no_open_order="add",
    )


@pytest.mark.parametrize(
    ("decision", "op", "quantity"),
    [
        (KitchenCommand("Lê Hương", "add", 2), "add", 2),  # 3.3
        (KitchenCommand("Lê Hương", "reduce", 1), "reduce", 1),  # 3.3
        (KitchenCommand("Lê Hương", "cancel"), "cancel", None),  # 3.4, 3.11: the guard makes a total of 0 a cancel
        (KitchenCommand("Lê Hương", "delete"), "delete", None),  # 3.5
    ],
)
def test_a_change_is_sent_as_it_was_said(decision: KitchenCommand, op: str, quantity: int | None) -> None:
    """Given a change for a customer of the day, when its line is made, then it has that op and number, and opens no
    order when none is open: protects against a cancel or a reduce that makes an order."""
    line = line_of(decision)

    assert (line.op, line.quantity, line.customer_id, line.on_no_open_order) == (op, quantity, "zalo:1", None)


@pytest.mark.parametrize(("spoken_op", "op", "fallback"), [("total", "set", "add"), ("add", "add", None)])
def test_a_new_name_with_a_number_opens_an_order(spoken_op: str, op: str, fallback: str | None) -> None:
    """Given a name with no order that day, when the chef says a number or an add, then the line opens an order under
    the spoken name, each word with a capital, and with no customer id (4.3): protects a walk-in from being refused."""
    line = line_of(KitchenCommand("cô thảo", spoken_op, 2))  # type: ignore[arg-type]

    assert (line.op, line.quantity, line.on_no_open_order) == (op, 2, fallback)
    assert (line.customer_name, line.customer_id) == ("Cô Thảo", None)


# --- commands that change nothing -------------------------------------------------------------------------------------


def test_a_name_that_fits_two_customers_makes_no_line_and_lists_them() -> None:
    """Given two customers named Hương, when only "Hương" is said, then there is no line and both names are given (4.2):
    protects a customer's food, and tells the chef which full name to say."""
    failed = failure_of(KitchenCommand("Hương", "total", 4))

    assert failed == Failed("ambiguous", "Hương", ("Lê Hương", "Hương Giang"))


@pytest.mark.parametrize("op", ["reduce", "cancel", "delete"])
def test_a_change_for_an_unknown_name_makes_no_line(op: str) -> None:
    """Given a name with no order that day, when the chef takes portions off, cancels or deletes, then there is no line
    and the name is given back (4.4): protects against an order made by a cancel."""
    assert failure_of(KitchenCommand("Tuấn", op)) == Failed("not_found", "Tuấn")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("decision", "reason"),
    [(NotACommand("several"), "several"), (Blocked("another day"), "another day")],
)
def test_what_is_no_command_or_is_blocked_makes_no_line(decision: Decision, reason: str) -> None:
    """Given words that are no command, or that the guard blocked, when they are carried out, then there is no line and
    the chef is told they were not understood (2.2, 3.8, 3.9): protects against acting on a guess."""
    assert failure_of(decision) == Failed("not_understood", reason)


# --- error conditions -------------------------------------------------------------------------------------------------


def test_a_decision_about_a_zalo_message_is_refused() -> None:
    """Given a decision only a Zalo message can have, when a line is asked for, then it raises: protects against wiring
    the wrong handler."""
    with pytest.raises(ValueError, match="IgnoreMessage"):
        order_line(read_command(spoken_command()), IgnoreMessage("chat"))

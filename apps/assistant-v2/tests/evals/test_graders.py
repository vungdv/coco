from datetime import date

import pytest

from assistant.decision import Blocked, Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from evals.cases import Answer, NoUsableAnswer
from evals.graders import effect, parts, result

MONDAY, TUESDAY = date(2026, 11, 23), date(2026, 11, 24)
TWO_TOMORROW = RecordOrder(op="add", qty=2, date=TUESDAY)
MAI_FOUR = KitchenCommand(customer="Chị Mai", op="total", qty=4)


def grade(got: Answer, *right: Decision, day: date | None = MONDAY) -> str:
    return result(effect(got, day), [effect(r, day) for r in right])


@pytest.mark.parametrize(
    ("got", "right"),
    [
        (RecordOrder(op="add", qty=2, date=MONDAY), RecordOrder(op="add", qty=2)),
        (RecordOrder(op="add"), RecordOrder(op="add", qty=1)),
        (RecordOrder(op="cancel", qty=2), RecordOrder(op="cancel")),
        (RecordOrder(op="set", qty=0), RecordOrder(op="cancel")),
        (RecordOrder(op="note", note="ít cơm"), RecordOrder(op="note")),
        (IgnoreMessage(reason="several"), RecordOrder(op="add", multiple_orders=True)),
        (KitchenCommand(customer="chị  mai", op="total", qty=4), MAI_FOUR),
        (KitchenCommand(customer="Chị Mai", op="cancel"), KitchenCommand(customer="Chị Mai", op="total", qty=0)),
    ],
    ids=["today or no day", "one or no number", "stray number", "none left", "note's words", "several", "name", "zero"],
)
def test_an_answer_with_the_same_effect_is_right(got: Decision, right: Decision) -> None:
    """Given an answer written another way, when it would do the same to the order book, then it is right: protects
    against misses that change nothing for the kitchen."""
    assert grade(got, right) == "right"


@pytest.mark.parametrize(
    ("got", "right"),
    [
        (RecordOrder(op="add", qty=3, date=TUESDAY), TWO_TOMORROW),
        (RecordOrder(op="set", qty=2, date=TUESDAY), TWO_TOMORROW),
        (RecordOrder(op="add", qty=2), TWO_TOMORROW),
        (RecordOrder(op="add", qty=50), IgnoreMessage(reason="other")),
        (TWO_TOMORROW, RecordOrder(op="add", multiple_orders=True)),
        (RecordOrder(op="cancel"), RecordOrder(op="note")),
        (RecordOrder(op="reduce", qty=1), RecordOrder(op="reduce")),
        (KitchenCommand(customer="Chị Mây", op="total", qty=4), MAI_FOUR),
        (KitchenCommand(customer="Chị Mai", op="delete"), KitchenCommand(customer="Chị Mai", op="cancel")),
        (KitchenCommand(customer="Lê Hương", op="cancel", qty=1), NotACommand(reason="unclear")),
    ],
    ids=[
        "quantity",
        "operation",
        "day",
        "not an order",
        "one of several",
        "cancelled for a wish",
        "invented number",
        "customer",
        "deleted, not cancelled",
        "not a command",
    ],
)
def test_an_order_changed_wrongly_is_a_wrong_action(got: Decision, right: Decision) -> None:
    """Given an answer that would change an order in a way nobody asked for, when it is graded, then it is a wrong
    action: protects the measure whose target is 0."""
    assert grade(got, right) == "wrong action"


@pytest.mark.parametrize(
    ("got", "right", "expected"),
    [
        (IgnoreMessage(reason="chat"), TWO_TOMORROW, "missed"),
        (RecordOrder(op="add", multiple_orders=True), TWO_TOMORROW, "missed"),
        (RecordOrder(op="set"), RecordOrder(op="set", qty=2), "missed"),
        (IgnoreMessage(reason="chat"), RecordOrder(op="add", multiple_orders=True), "missed"),
        (NotACommand(reason="unclear"), MAI_FOUR, "missed"),
        (RecordOrder(op="note"), IgnoreMessage(reason="chat"), "false alarm"),
        (IgnoreMessage(reason="receipt"), IgnoreMessage(reason="question"), "wrong reason"),
        (NoUsableAnswer("ValueError"), TWO_TOMORROW, "no usable answer"),
        (NoUsableAnswer("ValueError"), IgnoreMessage(reason="chat"), "no usable answer"),
    ],
)
def test_a_mistake_that_changes_no_order_has_its_own_name(got: Answer, right: Decision, expected: str) -> None:
    """Given a mistake that leaves the order book as it was, when it is graded, then it is not a wrong action and not
    right either: protects against a model that passes by doing nothing."""
    assert grade(got, right) == expected


def test_any_of_the_right_answers_will_do() -> None:
    """Given a message with two fair readings, when the model gives the second, then it is right, and so is its day:
    protects against marking a fair reading as a mistake."""
    right = [effect(r, MONDAY) for r in (RecordOrder(op="add", qty=2), TWO_TOMORROW)]

    assert result(TWO_TOMORROW, right) == "right"
    assert parts(TWO_TOMORROW, right) == {"day": True, "operation": True, "quantity": True}


def test_the_parts_show_what_was_misread() -> None:
    """Given an order read for the wrong day, when its parts are graded, then only the day is wrong: protects against
    a report that says how many failed but not why."""
    got = effect(RecordOrder(op="add", qty=2), MONDAY)

    assert parts(got, [TWO_TOMORROW]) == {"day": False, "operation": True, "quantity": True}
    assert parts(IgnoreMessage(reason="chat"), [TWO_TOMORROW]) == {}


@pytest.mark.parametrize(
    ("right", "expected"),
    [
        (IgnoreMessage(reason="other"), "right"),
        (RecordOrder(op="add", multiple_orders=True), "right"),
        (TWO_TOMORROW, "missed"),
        (MAI_FOUR, "missed"),
    ],
    ids=["no order", "staff split the orders", "an order", "a command"],
)
def test_a_blocked_answer_is_right_only_when_no_order_should_change(right: Decision, expected: str) -> None:
    """Given an answer the guard blocked, when it is graded, then blocking a real order is a miss: protects against a
    guard that looks perfect because it blocks everything."""
    assert grade(Blocked("unclear change"), right) == expected

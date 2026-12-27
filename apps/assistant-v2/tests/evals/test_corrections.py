"""Which orders go on the review list, and what the reviewer sees."""

import datetime as dt

import pytest

from evals.corrections import Line, Order, corrected, render

SINCE = dt.datetime.fromisoformat("2026-12-21T00:00:00+07:00")


def line(source: str, op: str, change: int, at: str, message: str = "", asked: int | None = None) -> Line:
    return Line(source, op, change, asked, message, dt.datetime.fromisoformat(f"2026-12-{at}:00+07:00"))


def order(*lines: Line, customer: str = "Mai") -> Order:
    return Order(customer, dt.date(2026, 12, 23), lines)


ZALO = line("zalo", "add", 5, "22T09:00", "mai cho chị 2 phần", asked=5)


def test_an_order_staff_changed_after_the_assistant_is_shown_with_its_message_and_the_correction() -> None:
    """Given a message read as 5 portions that the kitchen set to 2, when the list is made, then the customer's words,
    what the assistant wrote and the correction are shown together: protects against a misreading nobody can see."""
    found = corrected([order(line("staff", "set", -3, "22T10:00", asked=2), ZALO)], SINCE)
    assert render(found).splitlines() == [
        "1. Mai, order for 2026-12-23",
        '      2026-12-22 09:00  zalo   add 5, total 5  "mai cho chị 2 phần"',
        "   -> 2026-12-22 10:00  staff  set 2, total 2",
    ]


@pytest.mark.parametrize(
    "change",
    [
        line("staff", "cancel", -5, "22T10:00"),
        line("staff", "delete", -5, "22T10:00"),
        line("staff", "delete", 0, "22T10:00"),
        line("voice", "set", 1, "22T10:00", "Mai 6 suất", asked=6),
    ],
    ids=["cancelled", "deleted", "deleted when already 0", "changed by the chef's voice"],
)
def test_every_way_staff_can_correct_an_order_counts(change: Line) -> None:
    """Given an order the assistant wrote, when staff cancel, delete or change it, also by voice, then it is listed:
    protects against a wrong day, which staff can only fix by deleting the order."""
    assert len(corrected([order(ZALO, change)], SINCE)) == 1


def test_a_spoken_command_said_again_is_listed() -> None:
    """Given a command heard as 5, when the chef says it again as 3, then it is listed: protects against losing the
    misreadings of voice, which the chef corrects by voice."""
    heard = line("voice", "add", 5, "22T09:00", "Mai 5 suất", asked=5)
    assert len(corrected([order(heard, line("voice", "set", -2, "22T09:01", "Mai 3 suất", asked=3))], SINCE)) == 1


@pytest.mark.parametrize(
    "lines",
    [
        (ZALO,),
        (ZALO, line("staff", "note", 0, "22T10:00", "ít cơm")),
        (ZALO, line("staff", "set", 0, "22T10:00", asked=5)),
        (ZALO, line("zalo", "set", -3, "22T10:00", "à 2 phần thôi", asked=2)),
        (line("staff", "add", 1, "22T08:00", asked=1), line("staff", "set", 1, "22T08:30", asked=2), ZALO),
    ],
    ids=["no change", "only a note", "the total was right", "the customer changed it", "staff wrote it first"],
)
def test_what_is_not_a_correction_is_left_out(lines: tuple[Line, ...]) -> None:
    """Given an order nobody corrected, when the list is made, then it is not on it: protects the reviewer's time, and
    the customers' messages that need no reading."""
    assert corrected([order(*lines)], SINCE) == []


def test_only_corrections_since_the_day_asked_count_the_latest_last() -> None:
    """Given corrections before and after the first day, when the list is made, then only the later ones are on it, in
    the order they were made: protects against reviewing the same order every week."""
    old = order(line("zalo", "add", 5, "20T08:00"), line("staff", "set", -1, "20T23:59"), customer="Old")
    second = order(ZALO, line("staff", "set", -1, "22T12:00"), customer="Second")
    first = order(line("zalo", "add", 5, "20T08:00"), line("staff", "set", -1, "21T00:00"), customer="First")
    assert [c.order.customer for c in corrected([old, second, first], SINCE)] == ["First", "Second"]


def test_a_message_cannot_command_the_terminal() -> None:
    """Given a message with an escape sequence and line breaks, when it is shown, then it is plain text on one line:
    protects the reviewer's terminal from what a customer sends."""
    bad = line("zalo", "add", 5, "22T09:00", "2 phần\n\x1b[2J\x07nhé", asked=5)
    shown = render(corrected([order(bad, line("staff", "set", -3, "22T10:00", asked=2), customer="M\x1bai")], SINCE))
    assert '"2 phần [2Jnhé"' in shown
    assert "\x1b" not in shown and len(shown.splitlines()) == 3


def test_a_line_never_shows_its_words_in_an_error() -> None:
    """Given a line and its order, when Python prints them, as in a stack trace, then the words and the name are left
    out: protects against a copied error that holds a customer's message (Q-SEC-4)."""
    assert "chị" not in repr(ZALO) and "Mai" not in repr(order(ZALO))

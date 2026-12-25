from datetime import date
from typing import Any

import pytest

from assistant.adapters.event_queue import EventQueueClient
from assistant.decision import KitchenCommand, NotACommand
from assistant.event import CloudEvent
from assistant.failures import Unavailable
from assistant.handled import Handled
from assistant.order_book import AppliedLine, OrderLine
from assistant.voice.handler import VoiceHandler
from tests.fake_event_queue import API_KEY, SUPABASE_URL, FakeEventQueueApi
from tests.fake_order_book import FakeOrderBook
from tests.voice.spoken_command import DEADLINE, REPLIES, spoken_command

DAY = date(2026, 12, 21)
SET_4 = KitchenCommand("Lê Hương", "total", 4)


class Rig:
    """The handler on a fake order book and a fake queue, some seconds before (or after) the command's deadline."""

    def __init__(self, book: FakeOrderBook | None = None, left: float = 100, key: str = API_KEY) -> None:
        self.book = book or FakeOrderBook()
        self.api = FakeEventQueueApi()
        queue = EventQueueClient(SUPABASE_URL, key, http=self.api.client())
        self.handler = VoiceHandler(self.book, queue, clock=lambda: DEADLINE - left)

    def answers(self) -> list[dict[str, Any]]:
        return [row["event"] for row in self.api.queues.get(REPLIES, [])]

    def result(self) -> tuple[str, dict[str, Any]]:
        """The status and the result of the one answer."""
        [answer] = self.answers()
        return answer["data"]["status"], answer["data"]["result"]


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_command_changes_the_order_and_the_chef_gets_the_change() -> None:
    """Given a customer with an order of 7, when the chef says 4, then the total is 4 and the answer waits in the chef's
    own queue, in the command's trace, with the name, the new total and the change (voice-commands 5.2, 7.5): protects
    the chef from "not picked up" for a command that was done."""
    rig = Rig()
    event = spoken_command()
    rig.book.totals["zalo:1", DAY] = 7

    handled = rig.handler.handle(event, SET_4)

    assert rig.book.totals["zalo:1", DAY] == 4
    [answer] = rig.answers()
    assert {k: answer[k] for k in ("id", "source", "type", "subject", "traceparent")} == {
        "id": "/channels/voice|c1",
        "source": "/assistant",
        "type": "assistant.order.outcome.v1",
        "subject": "c1",
        "traceparent": event.traceparent,
    }
    assert rig.result() == (
        "done",
        {"op": "set", "order_id": "order of c1", "customer_name": "Lê Hương", "quantity": 4, "delta": -3},
    )
    assert (handled.status, handled.reason, handled.answered) == ("done", None, True)
    assert handled.applied and (handled.applied.op, handled.applied.total) == ("set", 4)


def test_a_command_not_understood_changes_nothing_and_the_chef_is_told() -> None:
    """Given words that are no command, when they are handled, then no line is added and the answer says why (3.8, 5.3):
    protects the chef from waiting for a change that will not come."""
    rig = Rig()

    assert rig.handler.handle(spoken_command(), NotACommand("several")) == Handled(
        "failed", "not_understood", answered=True
    )
    assert rig.book.lines == []
    assert rig.result() == ("failed", {"error": "not_understood", "detail": "several"})


def test_an_ambiguous_name_is_answered_with_the_customers_it_fits() -> None:
    """Given a name two customers share, when it is handled, then the answer lists both, and what is logged names
    nobody (4.2, 8.2, Q-SEC-4): protects the chef from guessing, and the customers' names from the log."""
    rig = Rig()

    handled = rig.handler.handle(spoken_command(), KitchenCommand("Hương", "total", 4))

    assert rig.result() == (
        "failed",
        {"error": "ambiguous", "detail": "Hương", "candidates": ["Lê Hương", "Hương Giang"]},
    )
    assert handled == Handled("failed", "ambiguous", answered=True)


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_a_change_with_no_open_order_is_answered_so() -> None:
    """Given a customer whose order was delivered, when the chef cancels it, then the answer says there is no open order
    (4.6): protects against a cancel shown as done."""
    rig = Rig()

    handled = rig.handler.handle(spoken_command(), KitchenCommand("Mai", "cancel"))

    assert handled == Handled("not_applied", "no_open_order", answered=True)
    assert rig.result() == ("failed", {"error": "no_open_order"})


def test_a_command_handled_again_in_time_is_a_replay_and_is_answered_done() -> None:
    """Given a command whose line is stored, when it is handled again before its deadline, then there is still one line
    and the answer is done (7.1): protects against a command that counts twice."""
    rig = Rig()
    rig.handler.handle(spoken_command(), SET_4)

    again = rig.handler.handle(spoken_command(), SET_4)

    assert again.applied and again.applied.result == "replay"
    assert len(rig.book.lines) == 1
    assert [a["data"]["status"] for a in rig.answers()] == ["done", "done"]
    assert len({a["id"] for a in rig.answers()}) == 1


@pytest.mark.parametrize("left", [0, -20])
def test_a_command_past_its_deadline_changes_nothing_and_the_chef_is_asked_to_check(left: float) -> None:
    """Given a command that comes back after a crash, or waited while the Assistant was away, when it is handled at or
    after its deadline, then no line is sent and the answer is `result_unknown` (7.2, order-intake 3.2, 3.8): protects
    an order the chef has changed by hand since, and never says "failed" for a line that may be stored."""
    rig = Rig(left=left)

    rig.handler.handle(spoken_command(), SET_4)

    assert rig.book.lines == []
    assert rig.result() == ("failed", {"error": "result_unknown", "detail": "deadline"})


@pytest.mark.parametrize("left", [0, -1])
def test_a_late_command_is_answered_before_the_model_is_asked(left: float) -> None:
    """Given a command at or past its deadline, when the handler is asked whether it is too late, then the chef is told
    to check the order (order-intake 3.8): protects the chef from silence while the model is down."""
    rig = Rig(left=left)

    assert rig.handler.too_late(spoken_command()) == Handled("failed", "result_unknown", answered=True)
    assert rig.result() == ("failed", {"error": "result_unknown", "detail": "deadline"})


@pytest.mark.parametrize("command", [spoken_command(), spoken_command(deadline="soon")], ids=["in time", "malformed"])
def test_a_command_that_is_not_late_is_left_for_the_turn(command: CloudEvent) -> None:
    """Given a command with time left, or one that cannot be read, when the handler is asked whether it is too late,
    then it says no and answers nothing: protects the chef from two answers to one command."""
    rig = Rig()

    assert rig.handler.too_late(command) is None
    assert rig.answers() == []


def test_a_command_that_wants_no_answer_is_carried_out() -> None:
    """Given a command with no `replyto`, when it is handled, then its line is added and nothing is published: protects
    against a run stopped by a script's event."""
    rig = Rig()

    handled = rig.handler.handle(spoken_command(replyto=None), SET_4)

    assert len(rig.book.lines) == 1 and rig.api.queues == {}
    assert (handled.status, handled.answered) == ("done", False)


# --- error conditions -------------------------------------------------------------------------------------------------


def test_a_command_with_no_usable_answer_from_the_model_is_answered() -> None:
    """Given a model answer that is no decision, when the handler is told, then the chef hears that the command was not
    understood (3.8, 7.5): protects the chef from silence."""
    rig = Rig()

    assert rig.handler.no_answer(spoken_command()) == Handled("failed", "not_understood", answered=True)
    assert rig.result() == ("failed", {"error": "not_understood", "detail": "invalid output"})


@pytest.mark.parametrize("bad", [{"orders": None}, {"orders": [{}]}, {"deadline": "soon"}, {"delivery_date": "mai"}])
def test_a_malformed_command_is_answered_and_changes_nothing(bad: dict[str, Any]) -> None:
    """Given an event with a part missing or wrong, when it is handled, with a decision or without, then no line is
    added and the answer is an assistant error: protects the queue from an event that would stop every run."""
    rig = Rig()

    rig.handler.handle(spoken_command(**bad), SET_4)
    rig.handler.no_answer(spoken_command(**bad))

    assert rig.book.lines == []
    assert [a["data"]["result"] for a in rig.answers()] == [{"error": "assistant_error", "detail": "invalid event"}] * 2


def test_a_conflict_is_answered_as_an_order_api_error() -> None:
    """Given the command's key was used with other content, when it is handled, then the first line stands and the chef
    hears that the command was not applied: protects against a "done" for a change that was refused."""

    class Conflicting(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            return AppliedLine("conflict")

    rig = Rig(Conflicting())

    rig.handler.handle(spoken_command(), SET_4)

    assert rig.result() == ("failed", {"error": "order_api_error", "detail": "conflict"})


def test_an_order_book_that_fails_raises_and_nothing_is_answered() -> None:
    """Given an order book that cannot take the line, when a command is handled, then it raises and the chef gets no
    answer yet: protects against an answer that is wrong once the command is handled again."""

    class Down(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            raise RuntimeError("order book: HTTP 500")

    rig = Rig(Down())

    with pytest.raises(RuntimeError, match="HTTP 500"):
        rig.handler.handle(spoken_command(), SET_4)
    assert rig.answers() == []


def test_an_answer_that_cannot_be_published_raises() -> None:
    """Given a queue that refuses the answer, when a command is handled, then it raises: protects against removing a
    command whose answer the chef never gets (order-intake 3.6)."""
    with pytest.raises(Unavailable, match="HTTP 401"):
        Rig(key="wrong-key").handler.handle(spoken_command(), SET_4)

"""The runner waits out an unreachable queue (a dropped connection, a timeout, a 5xx) and stops for a bad key."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

import pytest

from assistant.intake_queue import CloudEvent, QueueUnavailable, QueueUnreachable
from assistant.intake_queue.testing import InMemoryEventQueue
from assistant.journal import Journal, MemoryJournalStore
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.worker import Dropped
from assistant.shared.retry import RetryPolicy


class Flaky(InMemoryEventQueue):
    """A queue whose calls of one `method` (on one queue, when given) fail as scripted, then work."""

    def __init__(self, *failures: Exception, method: str = "consume", queue: str | None = None) -> None:
        super().__init__()
        self.failures, self.method, self.only = list(failures), method, queue

    def _fail(self, method: str, queues=()) -> None:
        if self.failures and method == self.method and (self.only is None or self.only in queues):
            raise self.failures.pop(0)

    def consume(self, queues, *, wait=0):
        self._fail("consume", queues)
        return super().consume(queues, wait=0)

    def ack(self, event):
        self._fail("ack")
        super().ack(event)


def runner(queue, waits: list[float] | None = None) -> Runner:
    assistant = OrderAssistant([], publisher=None, journal=Journal(queue, MemoryJournalStore()))  # type: ignore[arg-type]
    return Runner(queue, assistant, tick_seconds=0.01, sleep=None if waits is None else waits.append)


@pytest.mark.parametrize("queue", ["reader.state", "journal", "inbox.zalo"])
def test_given_any_queue_is_unreachable_when_a_turn_is_taken_then_it_waits_and_asks_again(queue, caplog):
    """Risk: one timeout or dropped connection ends the whole Assistant, whichever call of the turn it hits."""
    waits: list[float] = []
    r = runner(Flaky(*[QueueUnreachable("slow")] * 5, queue=queue), waits)
    r.assistant._queues = ["inbox.zalo"]
    with caplog.at_level(logging.INFO):
        for _ in range(6):
            r.turn()
    assert waits == [2, 4, 8, 16, 32]
    assert caplog.records[-1].getMessage() == "queue_reachable after_failures=5"


def test_given_failures_in_a_row_then_the_wait_doubles_up_to_the_cap():
    """Risk: a long outage is hammered every second, or waited out for longer than a minute."""
    p = RetryPolicy()
    assert [p.delay(n) for n in range(1, 8)] == [2, 4, 8, 16, 32, 60, 60]


def test_given_the_queue_came_back_when_it_fails_again_then_the_wait_starts_again_from_the_shortest():
    waits: list[float] = []
    q = Flaky(QueueUnreachable("x"), QueueUnreachable("x"))
    r = runner(q, waits)
    for _ in range(3):
        r.turn()
    q.failures = [QueueUnreachable("x")]
    r.turn()
    assert waits == [2, 4, 2]


def test_given_the_ack_of_a_finished_try_is_lost_then_the_run_goes_on_and_the_event_is_handled_again():
    """Risk: a connection dropped right after an order was sent ends the Assistant, or loses the event."""
    waits: list[float] = []
    q = Flaky(QueueUnreachable("x"), method="ack")
    r = runner(q, waits)
    r.assistant._queues = ["inbox.zalo"]
    r.assistant.process = lambda d: Dropped()  # type: ignore[method-assign]
    q.publish("inbox.zalo", CloudEvent(id="a", source="s", type="t", time=datetime.now(UTC)))
    r.turn()
    assert waits == [2] and q.inflight("inbox.zalo")
    q.restart()  # the lease ends
    r.turn()
    assert q.depth("inbox.zalo") == 0


def test_given_a_stop_when_the_queue_is_unreachable_then_the_wait_ends_at_once():
    """Risk: Ctrl+C waits out a minute of backoff."""
    r = runner(Flaky(QueueUnreachable("x")))
    r.stop()
    started = time.monotonic()
    r.turn()
    assert time.monotonic() - started < 1


def test_given_a_key_the_api_refuses_then_the_run_still_stops():
    """Risk: a bad key is waited on for ever."""
    with pytest.raises(QueueUnavailable):
        runner(Flaky(QueueUnavailable("HTTP 401"))).run()

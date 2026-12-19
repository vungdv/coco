"""The runner waits out an unreachable queue (a dropped connection, a timeout, a 5xx) and stops for a bad key."""

from __future__ import annotations

import logging

import pytest

from assistant.intake_queue import QueueUnavailable, QueueUnreachable
from assistant.order_assistant import Runner
from assistant.shared.retry import RetryPolicy


class Flaky:
    """A queue whose consume fails as scripted, then has nothing."""

    def __init__(self, *failures: Exception) -> None:
        self.failures = list(failures)

    def consume(self, queues, *, wait=0):
        if self.failures:
            raise self.failures.pop(0)
        return None


def runner(queue) -> Runner:
    r = Runner(queue, assistant=None)  # type: ignore[arg-type]  # watch() does not touch the assistant
    r.outage_policy = RetryPolicy(base_seconds=0.001, max_seconds=0.004)
    return r


def test_given_an_unreachable_queue_when_watching_then_it_waits_and_asks_again_instead_of_raising(caplog):
    """Risk: one timeout or dropped connection ends the whole Assistant."""
    r = runner(Flaky(*[QueueUnreachable("slow")] * 5))
    with caplog.at_level(logging.WARNING):
        results = [r.watch() for _ in range(6)]
    assert results == [False] * 6
    assert [rec.getMessage().split("retry_in=")[1].split(" ")[0] for rec in caplog.records] == ["0s"] * 5


def test_given_failures_in_a_row_then_the_wait_doubles_up_to_the_cap():
    """Risk: a long outage is hammered every second, or waited out for longer than a minute."""
    p = RetryPolicy()
    assert [p.delay(n) for n in range(1, 8)] == [2, 4, 8, 16, 32, 60, 60]


def test_given_the_queue_comes_back_then_the_failure_count_starts_again():
    r = runner(Flaky(QueueUnreachable("x"), QueueUnreachable("x")))
    r.watch(), r.watch(), r.watch()
    assert r._outage["watch"] == 0


def test_given_a_stop_when_the_queue_is_unreachable_then_the_wait_ends_at_once():
    """Risk: Ctrl+C waits out a minute of backoff."""
    r = Runner(Flaky(QueueUnreachable("x")), assistant=None)  # type: ignore[arg-type]
    r.stop()
    assert r.watch() is False  # returns at once: the stop event is already set


def test_given_a_key_the_api_refuses_then_the_run_still_stops():
    """Risk: a bad key is waited on for ever."""
    r = runner(Flaky(QueueUnavailable("HTTP 401")))
    with pytest.raises(QueueUnavailable):
        r.watch()

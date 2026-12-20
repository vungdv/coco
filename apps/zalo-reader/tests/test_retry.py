"""Publishing again while the queue is out of reach: nothing skipped, nothing doubled, and a stop ends the wait."""

from __future__ import annotations

import pytest

from tests.fakes import RecordingQueue
from zalo_reader.ports import PublishAborted
from zalo_reader.retry import RetryingQueue, RetryPolicy

EVENT = {"id": "g1/1", "traceparent": "00-" + "1" * 32 + "-" + "2" * 16 + "-01"}


def test_given_a_queue_that_answers_then_the_event_is_published_once_with_no_wait():
    """Risk: the wrapper changes what reaches the queue when nothing is wrong."""
    q, waits = RecordingQueue(), []
    RetryingQueue(q, wait=lambda s: waits.append(s) or False).publish("inbox.zalo", EVENT)
    assert q.published == [("inbox.zalo", EVENT)] and waits == []


def test_given_the_queue_is_out_of_reach_when_it_comes_back_then_the_event_is_published_once():
    """Risk: an event is skipped, or published twice, while the queue is down (6.4)."""
    q, waits = RecordingQueue(fail_first=2), []
    RetryingQueue(q, wait=lambda s: waits.append(s) or False).publish("inbox.zalo", EVENT)
    assert len(q.on("inbox.zalo")) == 1 and len(waits) == 2


def test_given_the_queue_stays_out_of_reach_then_the_waits_double_up_to_the_cap():
    """Risk: a long outage is hammered with tries, or the wait grows without a limit."""
    q, waits = RecordingQueue(fail_first=5), []
    RetryingQueue(q, RetryPolicy(base_seconds=2, max_seconds=10), wait=lambda s: waits.append(s) or False).publish(
        "inbox.zalo", EVENT
    )
    assert waits == [2, 4, 8, 10, 10]


def test_given_the_queue_is_out_of_reach_when_stopped_then_the_publish_is_aborted_and_nothing_is_published():
    """Risk: a stop hangs on a queue that never answers, or an event is reported as published when it was not."""
    q = RecordingQueue(fail_first=99)
    with pytest.raises(PublishAborted):
        RetryingQueue(q, wait=lambda s: True).publish("inbox.zalo", EVENT)
    assert q.published == []


def test_given_a_stop_before_a_publish_fails_then_the_wait_ends_at_once():
    """Risk: `stop` does not reach the wait of a publish that is trying again."""
    q = RecordingQueue(fail_first=99)
    rq = RetryingQueue(q)
    rq.stop()
    with pytest.raises(PublishAborted):
        rq.publish("inbox.zalo", EVENT)

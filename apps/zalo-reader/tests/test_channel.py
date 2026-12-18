"""The Zalo channel: what reaches which queue, and what happens when the queue is out of reach."""

from __future__ import annotations

from datetime import datetime

from tests.fakes import RecordingQueue
from zalo_reader.channel import ZaloChannel
from zalo_reader.events import VN_TZ, Message, MessageReceived, ReaderState, ReaderStatus

M = Message(
    "g8209/1765593000000_42", "T", "Mai", False, "mai 2 phần", datetime(2026, 12, 13, 9, 30, tzinfo=VN_TZ), "42"
)


def test_given_a_message_then_it_is_published_to_the_zalo_inbox_with_a_trace():
    """Risk: a message is lost between the reader and the queue."""
    q = RecordingQueue()
    ZaloChannel(q).notify(MessageReceived(M))
    (e,) = q.on("inbox.zalo")
    assert e["id"] == M.key and e["traceparent"].startswith("00-") and q.on("reader.state") == []


def test_given_a_reader_state_then_it_is_published_to_the_reader_state_queue():
    q = RecordingQueue()
    ZaloChannel(q).notify(ReaderState(ReaderStatus.LOGIN_REQUIRED))
    (e,) = q.on("reader.state")
    assert e["data"] == {"state": "LOGIN_REQUIRED", "fatal": False} and q.on("inbox.zalo") == []


def test_given_the_same_state_twice_then_both_are_published_with_their_own_ids():
    """Risk: a repeated state shares an id, and a later one is taken for a replay."""
    q = RecordingQueue()
    ch = ZaloChannel(q)
    ch.notify(ReaderState(ReaderStatus.READY))
    ch.notify(ReaderState(ReaderStatus.READY))
    a, b = q.on("reader.state")
    assert a["id"] != b["id"]


def test_given_the_queue_is_out_of_reach_when_it_comes_back_then_the_message_is_published_once():
    """Risk: a message is skipped, or published twice, while the queue is down (6.4)."""
    q = RecordingQueue(fail_first=2)
    waits: list[float] = []
    ZaloChannel(q, wait=lambda s: waits.append(s) or False).notify(MessageReceived(M))
    assert len(q.on("inbox.zalo")) == 1 and len(waits) == 2


def test_given_the_queue_is_out_of_reach_when_stopped_then_the_publish_ends_without_publishing():
    q = RecordingQueue(fail_first=99)
    ZaloChannel(q, wait=lambda s: True).notify(MessageReceived(M))
    assert q.published == []

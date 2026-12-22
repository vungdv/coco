"""ZaloReader: what it publishes, the states it logs, browser give-up, threading, a stop while publishing."""

from __future__ import annotations

import logging
import threading
from datetime import datetime

import pytest

from tests.fakes import RecordingQueue
from zalo_reader.adapter import PollResult
from zalo_reader.events import VN_TZ, Message, ReaderStatus
from zalo_reader.ports import PublishAborted
from zalo_reader.source import ZaloReader


def m(key):
    return Message(key, "Shop", "An", False, "x", datetime(2026, 11, 23, 9, tzinfo=VN_TZ))


class Rec(RecordingQueue):
    """A recording queue that says when the first event arrived."""

    def __init__(self):
        super().__init__()
        self.got = threading.Event()

    def publish(self, queue, event):
        super().publish(queue, event)
        self.got.set()

    @property
    def message_ids(self):
        return [e["id"] for e in self.on("inbox.zalo")]


class FakePoller:
    def __init__(self, results):
        self.results = list(results)

    def poll(self):
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


class FakeDriver:
    def __init__(self, relaunches=3):
        self.relaunches, self.opened = relaunches, 0

    def ensure_open(self):
        self.opened += 1

    def eval_json(self, js):
        return None

    def relaunch(self):
        self.relaunches -= 1
        return self.relaunches >= 0


def reader(results, driver=None):
    rec = Rec()
    return ZaloReader(rec, FakePoller(results), driver or FakeDriver(), poll_interval_seconds=0.01), rec


@pytest.fixture
def states(caplog):
    """The states the reader logged, as (state, fatal), oldest first."""
    caplog.set_level(logging.INFO, logger="zalo_reader.source")
    return lambda: [r.args for r in caplog.records if r.msg.startswith("reader_state ")]


def test_given_messages_then_each_is_published_to_the_inbox_once_with_a_trace():
    """Risk: a message is lost or doubled, or it carries no trace."""
    ready = PollResult(ReaderStatus.READY, [m("g1/a"), m("g1/b")])
    r, rec = reader([ready, ready, PollResult(ReaderStatus.READY, [m("g1/b"), m("g1/c")])])
    r.run_once()
    r.run_once()
    r.run_once()
    assert rec.message_ids == ["g1/a", "g1/b", "g1/c"]
    assert {q for q, _ in rec.published} == {"inbox.zalo"}
    assert all(e["traceparent"].startswith("00-") for _, e in rec.published)


def test_given_a_message_that_cannot_be_a_valid_event_then_it_is_logged_once_and_never_published(caplog):
    """Risk: a misread message reaches the queue, stops the reader, or fills the log on every poll."""
    caplog.set_level(logging.WARNING, logger="zalo_reader.source")
    ready = PollResult(ReaderStatus.READY, [m("g1/a"), m("no-conversation"), m("g1/b")])
    r, rec = reader([ready, ready])
    assert r.run_once() and r.run_once()
    assert rec.message_ids == ["g1/a", "g1/b"]
    unreadable = [r.getMessage() for r in caplog.records if r.msg.startswith("message_unreadable")]
    assert len(unreadable) == 1 and "key=no-conversation" in unreadable[0]


@pytest.mark.parametrize("status", list(ReaderStatus))
def test_given_a_poll_with_no_new_message_then_nothing_is_published(status, states):
    """Risk: the queue fills with events that are not messages, as it did with the reader's state every minute."""
    r, rec = reader([PollResult(status)], FakeDriver(relaunches=0))
    r.run_once()
    assert rec.published == []
    assert states()[0][0] == status.value


def test_states_are_logged_and_waiting_never_exits(states):
    r, _ = reader([PollResult(ReaderStatus.LOGIN_REQUIRED), PollResult(ReaderStatus.NO_CHAT_OPEN)])
    assert r.run_once() and r.run_once() and r.run_once()
    assert states() == [("LOGIN_REQUIRED", False), ("NO_CHAT_OPEN", False)]


def test_browser_failure_relaunches_then_gives_up_fatally(states):
    bad = PollResult(ReaderStatus.BROWSER_FAILED)
    r, _ = reader([bad], FakeDriver(relaunches=2))
    assert [r.run_once() for _ in range(3)] == [True, True, False]
    assert states()[-1] == ("BROWSER_FAILED", True)


def test_thread_starts_opens_browser_and_stops():
    driver = FakeDriver()
    r, rec = reader([PollResult(ReaderStatus.READY, [m("g1/a")])], driver)
    r.start()
    assert rec.got.wait(2)
    r.stop()
    assert not r._thread.is_alive() and driver.opened == 1
    assert "g1/a" in rec.message_ids


def test_crash_is_logged_fatally(states):
    class Boom(FakePoller):
        def poll(self):
            raise RuntimeError("bug")

    r = ZaloReader(Rec(), Boom([]), FakeDriver(), poll_interval_seconds=0.01)
    r.start()
    assert r.finished.wait(2)
    assert states() == [("BROWSER_FAILED", True)]


def test_given_a_state_that_does_not_change_then_it_is_logged_again_after_the_repeat_interval(states):
    """Risk: whoever reads the log later never learns the reader is still running (preorder 8.2)."""
    now = [0.0]
    ready = PollResult(ReaderStatus.READY)
    r = ZaloReader(Rec(), FakePoller([ready]), FakeDriver(), poll_interval_seconds=0.01, clock=lambda: now[0])
    r.run_once()
    now[0] = 30
    r.run_once()
    assert len(states()) == 1
    now[0] = 61
    r.run_once()
    assert states() == [("READY", False), ("READY", False)]


def test_given_a_browser_that_cannot_be_restarted_then_the_fatal_state_is_logged_and_the_reader_finishes(states):
    """Risk: the app keeps running with no browser, or exits without saying why (preorder 8.5)."""
    failed = PollResult(ReaderStatus.BROWSER_FAILED)
    r, _ = reader([failed], FakeDriver(relaunches=0))
    r.start()
    assert r.finished.wait(5)
    assert states()[-1] == ("BROWSER_FAILED", True)


def test_given_a_stop_while_the_queue_is_out_of_reach_then_the_reader_finishes_and_logs_no_fatal_state(states):
    """Risk: a stop hangs the reader on a queue that never answers, or the crash path logs a false fatal state."""

    class Aborting(RecordingQueue):
        def publish(self, queue, event):
            raise PublishAborted(queue)

    q = Aborting()
    poller = FakePoller([PollResult(ReaderStatus.READY, [m("g1/a")])])
    r = ZaloReader(q, poller, FakeDriver(), poll_interval_seconds=0.01)
    r.start()
    assert r.finished.wait(5)
    assert q.published == []
    assert states() == [("READY", False)]


class FakeLogin:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def on_login_page(self):
        self.calls.append("page")
        if self.fail:
            raise RuntimeError("boom")

    def on_no_login_needed(self):
        self.calls.append("none")

    def close(self):
        self.calls.append("close")


def reader_with_login(states, login):
    q = Rec()
    poller = FakePoller([PollResult(s) for s in states])
    return ZaloReader(q, poller, FakeDriver(), poll_interval_seconds=0.01, login=login), q


def test_given_the_login_page_then_the_state_is_logged_and_the_login_keeper_is_told(states):
    """10.7, 10.4. Risk: the state is not reported while a login is needed, or the code is not kept."""
    login = FakeLogin()
    r, _ = reader_with_login([ReaderStatus.LOGIN_REQUIRED, ReaderStatus.READY], login)
    r.run_once()
    r.run_once()
    assert states() == [("LOGIN_REQUIRED", False), ("READY", False)]
    assert login.calls == ["page", "none"]


def test_given_the_login_keeper_fails_then_reading_goes_on(states):
    """10.7. Risk: a problem with the code stops the reader."""
    login = FakeLogin(fail=True)
    r, _ = reader_with_login([ReaderStatus.LOGIN_REQUIRED], login)
    assert r.run_once() is True
    assert states() == [("LOGIN_REQUIRED", False)]


def test_given_a_stop_then_the_login_keeper_is_closed():
    """10.5."""
    login = FakeLogin()
    r, _ = reader_with_login([ReaderStatus.READY], login)
    r.start()
    assert r.finished.wait(0.2) is False  # still reading
    r.stop()
    assert r.finished.wait(5) and login.calls[-1] == "close"

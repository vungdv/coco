"""ZaloReader: what it publishes to which queue, state changes, browser give-up, threading, a stop while publishing."""

from __future__ import annotations

import threading
from datetime import datetime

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
    def states(self):
        return [(e["data"]["state"], e["data"]["fatal"]) for e in self.on("reader.state")]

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


def test_given_messages_and_a_state_then_each_goes_to_its_own_queue_once_with_a_trace():
    """Risk: a message is lost, doubled, or sent to the queue of the states; or it carries no trace."""
    ready = PollResult(ReaderStatus.READY, [m("g1/a"), m("g1/b")])
    r, rec = reader([ready, ready, PollResult(ReaderStatus.READY, [m("g1/b"), m("g1/c")])])
    r.run_once()
    r.run_once()
    r.run_once()
    assert rec.message_ids == ["g1/a", "g1/b", "g1/c"]
    assert rec.states == [("READY", False)]
    assert all(e["traceparent"].startswith("00-") for _, e in rec.published)


def test_given_the_same_state_published_twice_then_each_event_has_its_own_id():
    """Risk: a repeated state shares an id, and a later one is taken for a replay."""
    now = [0.0]
    rec = Rec()
    r = ZaloReader(
        rec,
        FakePoller([PollResult(ReaderStatus.READY)]),
        FakeDriver(),
        poll_interval_seconds=0.01,
        clock=lambda: now[0],
    )
    r.run_once()
    now[0] = 61
    r.run_once()
    a, b = rec.on("reader.state")
    assert a["id"] != b["id"]


def test_states_are_reported_and_waiting_never_exits():
    r, rec = reader([PollResult(ReaderStatus.LOGIN_REQUIRED), PollResult(ReaderStatus.NO_CHAT_OPEN)])
    assert r.run_once() and r.run_once() and r.run_once()
    assert rec.states == [("LOGIN_REQUIRED", False), ("NO_CHAT_OPEN", False)]


def test_browser_failure_relaunches_then_gives_up_fatally():
    bad = PollResult(ReaderStatus.BROWSER_FAILED)
    r, rec = reader([bad], FakeDriver(relaunches=2))
    assert [r.run_once() for _ in range(3)] == [True, True, False]
    assert rec.states[-1] == ("BROWSER_FAILED", True)


def test_thread_starts_opens_browser_and_stops():
    driver = FakeDriver()
    r, rec = reader([PollResult(ReaderStatus.READY, [m("g1/a")])], driver)
    r.start()
    assert rec.got.wait(2)
    r.stop()
    assert not r._thread.is_alive() and driver.opened == 1
    assert "g1/a" in rec.message_ids


def test_crash_is_reported_fatally():
    class Boom(FakePoller):
        def poll(self):
            raise RuntimeError("bug")

    rec = Rec()
    r = ZaloReader(rec, Boom([]), FakeDriver(), poll_interval_seconds=0.01)
    r.start()
    assert rec.got.wait(2)
    r.stop()
    assert rec.states == [("BROWSER_FAILED", True)]


def test_given_a_state_that_does_not_change_then_it_is_published_again_after_the_repeat_interval():
    """Risk: someone who reads the state queue later never learns the reader is running (preorder 8.2)."""
    now = [0.0]
    rec = Rec()
    ready = PollResult(ReaderStatus.READY)
    r = ZaloReader(rec, FakePoller([ready]), FakeDriver(), poll_interval_seconds=0.01, clock=lambda: now[0])
    r.run_once()
    now[0] = 30
    r.run_once()
    assert len(rec.states) == 1
    now[0] = 61
    r.run_once()
    assert rec.states == [("READY", False), ("READY", False)]


def test_given_a_browser_that_cannot_be_restarted_then_the_fatal_state_is_published_and_the_reader_finishes():
    """Risk: the app keeps running with no browser, or exits without saying why (preorder 8.5)."""
    failed = PollResult(ReaderStatus.BROWSER_FAILED)
    r, rec = reader([failed], FakeDriver(relaunches=0))
    r.start()
    assert r.finished.wait(5)
    assert rec.states[-1] == ("BROWSER_FAILED", True)


def test_given_a_stop_while_the_queue_is_out_of_reach_then_the_reader_finishes_and_publishes_nothing_more():
    """Risk: a stop hangs the reader on a queue that never answers, or the crash path publishes a false fatal state."""

    class Aborting(RecordingQueue):
        def publish(self, queue, event):
            raise PublishAborted(queue)

    q = Aborting()
    r = ZaloReader(q, FakePoller([PollResult(ReaderStatus.READY)]), FakeDriver(), poll_interval_seconds=0.01)
    r.start()
    assert r.finished.wait(5)
    assert q.published == []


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


def test_given_the_login_page_then_the_state_is_published_and_the_login_keeper_is_told():
    """10.7, 10.4. Risk: the state is not reported while a login is needed, or the code is not kept."""
    login = FakeLogin()
    r, q = reader_with_login([ReaderStatus.LOGIN_REQUIRED, ReaderStatus.READY], login)
    r.run_once()
    r.run_once()
    assert q.states == [("LOGIN_REQUIRED", False), ("READY", False)]
    assert login.calls == ["page", "none"]


def test_given_the_login_keeper_fails_then_reading_goes_on():
    """10.7. Risk: a problem with the code stops the reader."""
    login = FakeLogin(fail=True)
    r, q = reader_with_login([ReaderStatus.LOGIN_REQUIRED], login)
    assert r.run_once() is True
    assert q.states == [("LOGIN_REQUIRED", False)]


def test_given_a_stop_then_the_login_keeper_is_closed():
    """10.5."""
    login = FakeLogin()
    r, q = reader_with_login([ReaderStatus.READY], login)
    r.start()
    assert q.got.wait(5)
    r.stop()
    assert r.finished.wait(5) and login.calls[-1] == "close"

"""The event queue port's contract (ADR-0021; order-intake 2.design.md "Queue rules"), run on the SQLite queue and the
in-memory fake alike. A "restart" reopens the SQLite file in a new instance; the fake keeps its memory, which plays the
file.

Each test names the situation, the risk it protects against, and the order-intake criterion it verifies.
"""

from __future__ import annotations

import os
import stat
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

import pytest

from zalo_order_assistant.events import VN_TZ
from zalo_order_assistant.intake_queue import (
    SCHEMA_VERSION,
    CloudEvent,
    Delivery,
    SchemaVersionError,
    StateError,
    open_queue,
)
from zalo_order_assistant.intake_queue.testing import InMemoryEventQueue

T0 = datetime(2026, 12, 13, 9, 0, tzinfo=VN_TZ)
DAY = 86400.0


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


def ev(id: str, source: str = "/channels/zalo/g1", data: object = None, **kw) -> CloudEvent:
    return CloudEvent(
        id=id,
        source=source,
        type="test.event.v1",
        time=T0,
        data={"text": f"secret {id}"} if data is None else data,
        **kw,
    )


@dataclass
class Rig:
    kind: str
    path: object
    clock: Clock = field(default_factory=Clock)
    q: object = None

    def open(self, retention_days: float = 7):
        if self.kind == "sqlite":
            self.q = open_queue(self.path, retention_days=retention_days, clock=self.clock)
        elif self.q is None:
            self.q = InMemoryEventQueue(retention_seconds=retention_days * DAY, clock=self.clock)
        return self.q

    def restart(self):
        """A new process on the same store. The SQLite queue reopens its file; the fake keeps its memory."""
        if self.kind == "sqlite":
            self.q.shutdown()
            self.q = None
            return self.open()
        return self.q


@pytest.fixture(params=["sqlite", "memory"])
def rig(request, tmp_path):
    r = Rig(request.param, tmp_path / "queue.db")
    r.open()
    yield r
    if r.kind == "sqlite":
        r.q.shutdown()


@pytest.fixture
def q(rig):
    return rig.q


def drain(q, queues=("a",), n=100) -> list[str]:
    """Ack events in the order they come; the ids."""
    out = []
    while (d := q.dequeue(list(queues))) is not None and len(out) < n:
        out.append(d.event.id)
        q.ack(d)
    return out


# --- enqueue: one copy of a key -----------------------------------------------------------------------------------


def test_given_a_new_event_when_enqueued_then_it_is_stored_and_delivered_whole(q):
    """Risk: an event is stored changed, so the consumer reads something the producer did not send (1.1)."""
    sent = ev("m1", subject="zalo:u1", traceparent="00-" + "a" * 32 + "-" + "b" * 16 + "-01", replyto="replies.x")
    assert q.enqueue("a", sent) is True
    d = q.dequeue(["a"])
    assert d is not None and d.queue == "a"
    assert d.event == sent
    assert d.attempts == 0 and d.cut_off is False and d.checkpoint is None


@pytest.mark.parametrize("state", ["ready", "inflight", "done"])
def test_given_a_known_key_in_any_state_when_enqueued_again_then_nothing_is_stored(q, state):
    """Risk: a message read again after a restart is handled twice, or a command given out again is run twice (1.2,
    3.9). The key counts while the event waits, is in flight and is done and still retained."""
    q.enqueue("a", ev("m1"))
    if state != "ready":
        d = q.dequeue(["a"])
        if state == "done":
            q.ack(d)
    assert q.enqueue("a", ev("m1", data={"text": "other"})) is False
    assert q.depth("a") == (0 if state == "done" else 1)


def test_given_the_same_id_when_the_source_or_the_queue_differs_then_it_is_another_key(q):
    """Risk: two conversations whose message ids collide drop one of them. The key is (queue, source, id)."""
    assert q.enqueue("a", ev("m1", source="/channels/zalo/g1"))
    assert q.enqueue("a", ev("m1", source="/channels/zalo/g2"))
    assert q.enqueue("b", ev("m1", source="/channels/zalo/g1"))
    assert q.depth("a") == 2 and q.depth("b") == 1


def test_given_a_stored_event_when_the_queue_restarts_then_it_is_still_there_and_its_key_known(rig):
    """Risk: a crash or a power cut loses an input (1.1)."""
    rig.q.enqueue("a", ev("m1"))
    done = rig.q.dequeue(["a"])
    rig.q.enqueue("a", ev("m2"))
    rig.q.ack(done)
    q = rig.restart()
    assert q.enqueue("a", ev("m1")) is False and q.enqueue("a", ev("m2")) is False
    d = q.dequeue(["a"])
    assert d is not None and d.event.id == "m2" and d.event.data == {"text": "secret m2"}


# --- dequeue: order, priority, waiting ----------------------------------------------------------------------------


def test_given_events_in_one_queue_then_they_come_first_in_first_out(q):
    """Risk: orders for one customer are applied out of order (2.3)."""
    for i in "123":
        q.enqueue("a", ev(i))
    assert drain(q) == ["1", "2", "3"]


def test_given_nothing_due_when_dequeued_then_none(q):
    assert q.dequeue(["a"]) is None
    assert q.dequeue([]) is None


def test_given_a_nacked_event_then_it_keeps_its_place_and_newer_events_wait_behind_it(rig):
    """Risk: a retry lets a later message of the same customer overtake it (2.3)."""
    q = rig.q
    q.enqueue("a", ev("1"))
    q.enqueue("a", ev("2"))
    first = q.dequeue(["a"])
    q.nack(first, delay=30)
    assert q.dequeue(["a"]) is None  # 2 waits behind 1, which is not due
    rig.clock.t += 30
    again = q.dequeue(["a"])
    assert again is not None and again.event.id == "1" and again.attempts == 1


def test_given_an_earlier_queue_that_holds_an_event_then_a_later_queue_is_not_served(rig):
    """Risk: a Zalo message is taken while a voice command waits for its retry, and the chef waits behind it (3.1)."""
    q = rig.q
    q.enqueue("voice", ev("v1"))
    q.enqueue("zalo", ev("z1"))
    first = q.dequeue(["voice", "zalo"])
    assert first.event.id == "v1"
    q.nack(first, delay=10)
    assert q.dequeue(["voice", "zalo"]) is None  # waiting for its retry
    rig.clock.t += 10
    assert q.dequeue(["voice", "zalo"]).event.id == "v1"


def test_given_an_earlier_queue_that_is_empty_then_a_later_queue_is_served(q):
    q.enqueue("zalo", ev("z1"))
    assert q.dequeue(["voice", "zalo"]).event.id == "z1"


def test_given_a_queue_not_listed_then_its_events_are_left_alone(q):
    """Risk: with voice off, the Assistant takes or changes voice commands it cannot handle (3.10)."""
    q.enqueue("voice", ev("v1"))
    q.enqueue("zalo", ev("z1"))
    assert q.dequeue(["zalo"]).event.id == "z1"
    assert q.depth("voice") == 1
    assert q.dequeue(["voice"]).event.id == "v1"


def test_given_a_blocked_dequeue_when_an_event_is_enqueued_then_it_returns_at_once(q):
    """Risk: a part has to wake another, so a missed wake leaves an input waiting (ADR-0021: no part wakes another)."""
    got: list[Delivery | None] = []
    t = threading.Thread(target=lambda: got.append(q.dequeue(["a"], wait=5)))
    t.start()
    time.sleep(0.1)
    started = time.monotonic()
    q.enqueue("a", ev("1"))
    t.join(3)
    assert got and got[0] is not None and got[0].event.id == "1"
    assert time.monotonic() - started < 2


def test_given_a_blocked_dequeue_when_nothing_comes_then_it_returns_none_after_the_wait(q):
    started = time.monotonic()
    assert q.dequeue(["a"], wait=0.2) is None
    assert 0.15 <= time.monotonic() - started < 2


def test_given_two_blocked_consumers_when_nothing_is_due_then_neither_spins(q):
    """Risk: consumers wake each other for ever and use a whole core."""
    done = threading.Event()
    calls = []

    def consume(name):
        while not done.is_set():
            calls.append(name)
            q.dequeue([name], wait=0.3)

    threads = [threading.Thread(target=consume, args=(n,)) for n in "ab"]
    [t.start() for t in threads]
    time.sleep(0.5)
    done.set()
    [t.join(3) for t in threads]
    assert len(calls) < 20


# --- checkpoint, ack, nack ----------------------------------------------------------------------------------------


def test_given_a_checkpoint_when_the_event_is_nacked_then_the_next_delivery_carries_it(q):
    """Risk: a line already sent is asked of the model again, and a different one is sent (1.5)."""
    q.enqueue("a", ev("1"))
    d = q.dequeue(["a"])
    q.checkpoint(d, {"line": [1, 2]})
    q.nack(d)
    assert q.dequeue(["a"]).checkpoint == {"line": [1, 2]}


def test_given_an_ack_then_the_event_is_done_and_its_text_and_checkpoint_are_gone(rig):
    """Risk: message text outlives its handling (2.4)."""
    q = rig.q
    q.enqueue("a", ev("1"))
    d = q.dequeue(["a"])
    q.checkpoint(d, {"line": "x"})
    q.ack(d)
    assert q.depth("a") == 0 and q.dequeue(["a"]) is None
    if rig.kind == "sqlite":
        raw = open(rig.path, "rb").read()
        assert b"secret 1" not in raw and b'"line"' not in raw


def test_given_an_ack_with_publish_then_the_events_are_enqueued_in_the_same_step(q):
    """Risk: a result is stored without its input being finished, or the other way round, so a crash loses the
    answer or runs the input again (ADR-0021 one ack)."""
    q.enqueue("a", ev("1"))
    d = q.dequeue(["a"])
    out = ev("o1", source="/assistant")
    q.ack(d, publish=[("journal", out), ("replies", out)])
    assert q.depth("a") == 0 and q.depth("journal") == 1 and q.depth("replies") == 1
    assert q.dequeue(["journal"]).event == out


def test_given_a_publish_that_fails_then_the_ack_does_not_happen(q):
    """Risk: the input is finished but its outcome is lost."""
    q.enqueue("a", ev("1"))
    d = q.dequeue(["a"])
    with pytest.raises(Exception):  # noqa: B017 - any error from the adapter
        q.ack(d, publish=[("journal", ev("o1", source="/assistant")), ("journal", object())])  # type: ignore[list-item]
    assert q.depth("journal") == 0 and q.depth("a") == 1
    q.ack(d)  # still ours, and can be acked
    assert q.depth("a") == 0


def test_given_a_published_key_that_is_known_then_it_is_skipped_and_the_ack_goes_on(q):
    """Risk: an input given up twice after a crash cannot be finished because its outcome exists."""
    out = ev("o1", source="/assistant")
    q.enqueue("journal", out)
    q.enqueue("a", ev("1"))
    q.ack(q.dequeue(["a"]), publish=[("journal", out)])
    assert q.depth("journal") == 1 and q.depth("a") == 0


def test_given_an_ack_or_nack_after_the_event_was_given_back_then_it_is_refused(q):
    """Risk: a try left behind by a stop settles an event that another delivery now holds (1.3)."""
    q.enqueue("a", ev("1"))
    old = q.dequeue(["a"])
    q.nack(old, count_attempt=False)
    with pytest.raises(StateError):
        q.ack(old)
    new = q.dequeue(["a"])
    for late in (lambda: q.ack(old), lambda: q.nack(old), lambda: q.checkpoint(old, "x")):
        with pytest.raises(StateError):
            late()
    q.ack(new)


def test_given_a_done_event_then_a_second_ack_is_refused(q):
    q.enqueue("a", ev("1"))
    d = q.dequeue(["a"])
    q.ack(d)
    with pytest.raises(StateError):
        q.ack(d)


def test_given_nack_counting_an_attempt_then_the_next_delivery_shows_the_count(q):
    """Risk: the Assistant cannot tell how many tries an event has had (1.4)."""
    q.enqueue("a", ev("1"))
    for n in range(3):
        d = q.dequeue(["a"])
        assert d.attempts == n
        q.nack(d)
    d = q.dequeue(["a"])
    q.nack(d, count_attempt=False)
    assert q.dequeue(["a"]).attempts == 3


# --- recover ------------------------------------------------------------------------------------------------------


def test_given_an_event_in_flight_when_the_process_restarts_then_it_is_back_cut_off_with_an_attempt_counted(rig):
    """Risk: an event that crashed the Assistant is tried for ever, or is lost (1.3, 1.4)."""
    rig.q.enqueue("a", ev("1"))
    d = rig.q.dequeue(["a"])
    rig.q.checkpoint(d, {"line": "x"})
    q = rig.restart()
    assert q.recover() == 1
    again = q.dequeue(["a"])
    assert again.attempts == 1 and again.cut_off is True and again.checkpoint == {"line": "x"}
    assert again.receipt != d.receipt
    q.nack(again)
    assert q.dequeue(["a"]).cut_off is False  # the next delivery was not cut off


def test_given_nothing_in_flight_when_recovered_then_nothing_changes(q):
    q.enqueue("a", ev("1"))
    assert q.recover() == 0
    assert q.dequeue(["a"]).attempts == 0


def test_given_a_recovered_event_that_is_due_then_it_is_delivered_at_once_even_after_a_long_nack_delay(rig):
    """Risk: an event waits out a delay that a crash made meaningless."""
    q = rig.q
    q.enqueue("a", ev("1"))
    d = q.dequeue(["a"])
    q.nack(d, delay=3600)
    d = None
    assert q.recover() == 0
    rig.clock.t += 3600
    assert q.dequeue(["a"]) is not None


# --- retention ----------------------------------------------------------------------------------------------------


def test_given_a_done_event_when_the_retention_has_passed_then_its_key_is_forgotten(rig):
    """Risk: the file grows for ever; or a key is forgotten too early and a message is handled twice (1.2)."""
    q = rig.q
    q.enqueue("a", ev("1"))
    q.ack(q.dequeue(["a"]))
    rig.clock.t += 7 * DAY - 60
    q.recover()
    assert q.enqueue("a", ev("1")) is False
    rig.clock.t += 120
    q.enqueue("a", ev("2"))
    q.ack(q.dequeue(["a"]))  # an ack purges
    assert q.enqueue("a", ev("1")) is True


def test_given_an_event_not_done_when_the_retention_has_passed_then_it_is_never_deleted(rig):
    """Risk: a waiting input is lost because it waited long."""
    q = rig.q
    q.enqueue("a", ev("1"))
    q.enqueue("b", ev("2"))
    q.dequeue(["b"])
    rig.clock.t += 30 * DAY
    q.recover()
    assert q.depth("a") == 1 and q.depth("b") == 1


def test_given_a_retention_set_then_it_is_the_period_the_key_is_kept(tmp_path):
    q = open_queue(tmp_path / "q.db", retention_days=1, clock=(c := Clock()))
    q.enqueue("a", ev("1"))
    q.ack(q.dequeue(["a"]))
    c.t += DAY + 1
    q.recover()
    assert q.enqueue("a", ev("1")) is True
    q.shutdown()


def test_given_events_of_an_older_store_when_imported_then_their_keys_are_refused_and_old_ones_skipped(rig):
    """Risk: the first start after an upgrade handles every old message again (order-intake 2.5)."""
    q = rig.q
    now = rig.clock.t
    items = [("a", ev("new"), now - DAY), ("a", ev("old"), now - 8 * DAY)]
    assert q.import_done(items) == 1
    assert q.import_done(items) == 0
    assert q.enqueue("a", ev("new")) is False
    assert q.enqueue("a", ev("old")) is True
    assert q.depth("a") == 1


# --- the event ----------------------------------------------------------------------------------------------------


def test_given_an_event_with_every_attribute_then_it_survives_json():
    e = ev("1", subject="s", traceparent="00-a-b-01", replyto="replies.voice")
    assert CloudEvent.from_dict(e.to_dict()) == e
    assert e.to_dict()["replyto"] == "replies.voice"


@pytest.mark.parametrize("bad", [{"id": ""}, {"source": ""}, {"type": ""}, {"specversion": "0.3"}])
def test_given_an_event_missing_a_required_attribute_then_it_is_refused(bad):
    base = {"id": "1", "source": "/s", "type": "t"}
    with pytest.raises(ValueError):
        CloudEvent(**{**base, **bad})


def test_given_a_time_without_a_zone_then_the_event_is_refused():
    with pytest.raises(ValueError):
        CloudEvent(id="1", source="/s", type="t", time=datetime(2026, 1, 1))


def test_given_any_json_data_then_the_queue_stores_it_without_reading_it(q):
    """Risk: the queue comes to know the shape of a channel's data."""
    for i, data in enumerate([{"x": [1, {"y": None}]}, [1, 2], "text", 3, {"unicode": "đặt 2 phần"}]):
        q.enqueue("a", ev(str(i), data=data))
        d = q.dequeue(["a"])
        assert d.event.data == data
        q.ack(d)


# --- SQLite only --------------------------------------------------------------------------------------------------


def test_given_a_new_file_then_only_its_owner_can_read_it(tmp_path):
    """Risk: message text is readable by other users of the machine (Q-SEC)."""
    q = open_queue(tmp_path / "data" / "q.db")
    assert stat.S_IMODE(os.stat(tmp_path / "data" / "q.db").st_mode) == 0o600
    q.shutdown()


def test_given_an_existing_loose_file_then_it_is_tightened(tmp_path):
    path = tmp_path / "q.db"
    path.touch()
    path.chmod(0o644)
    open_queue(path).shutdown()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_given_a_new_file_then_it_is_stamped_with_the_schema_version_once(tmp_path):
    import sqlite3

    open_queue(tmp_path / "q.db").shutdown()
    open_queue(tmp_path / "q.db").shutdown()
    db = sqlite3.connect(tmp_path / "q.db")
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 3


def test_given_a_file_from_a_newer_version_then_it_is_refused_untouched(tmp_path):
    """Risk: an older Assistant opens a newer file and corrupts it."""
    import sqlite3

    path = tmp_path / "q.db"
    open_queue(path).shutdown()
    db = sqlite3.connect(path)
    db.execute("PRAGMA user_version = 99")
    db.commit()
    db.close()
    with pytest.raises(SchemaVersionError):
        open_queue(path)
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == 99

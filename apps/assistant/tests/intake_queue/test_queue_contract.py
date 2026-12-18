"""The event queue port's contract (ADR-0021): what any standard queue offers (publish, consume, ack, nack, shutdown),
run on the SQLite queue and the in-memory fake alike. A "restart" reopens the SQLite file in a new instance; the fake
keeps its memory, which plays the file.

Each test names the situation, the risk it protects against, and the order-intake criterion it verifies.
"""

from __future__ import annotations

import hashlib
import os
import stat
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime

import pytest
import requests

from assistant.events import VN_TZ
from assistant.intake_queue import (
    SCHEMA_VERSION,
    CloudEvent,
    SchemaVersionError,
    StateError,
    SupabaseEventQueue,
    open_queue,
)
from assistant.intake_queue.testing import InMemoryEventQueue

T0 = datetime(2026, 12, 13, 9, 0, tzinfo=VN_TZ)


def ev(id: str, source: str = "/channels/zalo/g1", data: object = None, **kw) -> CloudEvent:
    return CloudEvent(
        id=id,
        source=source,
        type="test.event.v1",
        time=T0,
        data={"text": f"secret {id}"} if data is None else data,
        **kw,
    )


LOCAL_URL = "http://127.0.0.1:54321"
# The local Supabase's well-known service key (supabase start prints it); it works only against that local stack.
LOCAL_SERVICE_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImV4cCI6MTk4MzgxMjk5Nn0."
    "EGIM96RAZx35lJzdJsyH-qQwv8Hdp7fsn3W0YpN81IU"
)


class LocalSupabase:
    """A restaurant and an API key of their own on the local Supabase, so the suite touches no one else's events. The
    service key is used only here, to set up and to move time (expire leases); the queue under test gets the API key."""

    def __init__(self) -> None:
        self.url = os.environ.get("SUPABASE_TEST_URL", LOCAL_URL)
        service = os.environ.get("SUPABASE_TEST_SERVICE_KEY", LOCAL_SERVICE_KEY)
        self._rest = f"{self.url}/rest/v1"
        self._headers = {"apikey": service, "Authorization": f"Bearer {service}", "Prefer": "return=minimal"}
        self.restaurant = str(uuid.uuid4())
        self.api_key = f"contract-{uuid.uuid4()}"
        self._call("POST", "restaurants", json={"id": self.restaurant, "name": "queue contract test"})
        self._call("POST", "api_keys", json={
            "name": "queue contract test",
            "key_hash": hashlib.sha256(self.api_key.encode()).hexdigest(),
            "restaurant_id": self.restaurant,
        })

    def _call(self, method: str, path: str, **kw) -> requests.Response:
        r = requests.request(method, f"{self._rest}/{path}", headers=self._headers, timeout=10, **kw)
        r.raise_for_status()
        return r

    def empty(self) -> None:
        self._call("DELETE", f"event_queue?restaurant_id=eq.{self.restaurant}")

    def let_leases_run_out(self) -> None:
        """Time passes: every event in flight is ready again."""
        self._call("PATCH", f"event_queue?restaurant_id=eq.{self.restaurant}&lease_id=not.is.null",
                   json={"leased_until": "2000-01-01T00:00:00Z"})

    def drop(self) -> None:
        self.empty()
        self._call("DELETE", f"api_keys?restaurant_id=eq.{self.restaurant}")
        self._call("DELETE", f"restaurants?id=eq.{self.restaurant}")


@dataclass
class Rig:
    kind: str
    path: object
    q: object = None
    supabase: LocalSupabase | None = None

    def open(self):
        if self.kind == "sqlite":
            self.q = open_queue(self.path)
        elif self.kind == "supabase":
            self.q = SupabaseEventQueue(self.supabase.url, self.supabase.api_key, poll_interval=0.05)
        elif self.q is None:
            self.q = InMemoryEventQueue()
        return self.q

    def restart(self):
        """A new process on the same store. The SQLite queue reopens its file; the Supabase queue is a new adapter
        after its leases ran out; the fake keeps its memory."""
        if self.kind == "sqlite":
            self.q.shutdown()
            self.q = None
            return self.open()
        if self.kind == "supabase":
            self.q.shutdown()
            self.supabase.let_leases_run_out()
            return self.open()
        self.q.restart()
        return self.q


@pytest.fixture(scope="session")
def local_supabase():
    """The local Supabase with the Event Queue API served (`supabase start`, then `supabase functions serve`)."""
    try:
        local = LocalSupabase()
    except requests.RequestException as e:
        pytest.skip(f"no local Supabase to run the queue contract against: {type(e).__name__}")
    yield local
    local.drop()


@pytest.fixture(params=["sqlite", "memory", pytest.param("supabase", marks=pytest.mark.supabase)])
def rig(request, tmp_path):
    supabase = None
    if request.param == "supabase":
        supabase = request.getfixturevalue("local_supabase")
        supabase.empty()
    r = Rig(request.param, tmp_path / "queue.db", supabase=supabase)
    r.open()
    yield r
    if r.kind in ("sqlite", "supabase"):
        r.q.shutdown()


@pytest.fixture
def q(rig):
    return rig.q


def drain(q, queues=("a",), n=100) -> list[str]:
    """Ack events in the order they come; the ids."""
    out = []
    while (d := q.consume(list(queues))) is not None and len(out) < n:
        out.append(d.id)
        q.ack(d)
    return out


def test_given_a_new_event_when_published_then_it_is_delivered_whole(q):
    """Risk: an event is stored changed, so the consumer reads something the producer did not send."""
    sent = ev("m1", subject="zalo:u1", traceparent="00-" + "a" * 32 + "-" + "b" * 16 + "-01", replyto="replies.x")
    q.publish("a", sent)
    d = q.consume(["a"])
    assert d is not None and d == sent


def test_given_the_same_event_published_twice_then_it_is_delivered_twice(q):
    """Risk: a queue that drops what it thinks is a duplicate loses a message; deduplication is the consumer's."""
    q.publish("a", ev("m1"))
    q.publish("a", ev("m1"))
    assert drain(q) == ["m1", "m1"]


def test_given_a_stored_event_when_the_queue_restarts_then_it_is_still_there(rig):
    """Risk: a crash or a power cut loses an input."""
    rig.q.publish("a", ev("m1"))
    rig.q.publish("a", ev("m2"))
    rig.q.ack(rig.q.consume(["a"]))
    q = rig.restart()
    d = q.consume(["a"])
    assert d is not None and d.id == "m2" and d.data == {"text": "secret m2"}


def test_given_an_event_in_flight_when_the_process_restarts_then_it_is_delivered_again(rig):
    """Risk: an unclean exit leaves an event in flight for ever, so it is never handled."""
    rig.q.publish("a", ev("m1"))
    first = rig.q.consume(["a"])
    q = rig.restart()
    again = q.consume(["a"])
    assert again is not None and again.id == "m1" and again is not first
    with pytest.raises(StateError):  # the old holder's late answer is refused
        q.ack(first)


# --- consume: order, priority, waiting ----------------------------------------------------------------------------


def test_given_events_in_one_queue_then_they_come_first_in_first_out(q):
    """Risk: orders for one customer are applied out of order."""
    for i in "123":
        q.publish("a", ev(i))
    assert drain(q) == ["1", "2", "3"]


def test_given_nothing_published_when_consumed_then_none(q):
    assert q.consume(["a"]) is None
    assert q.consume([]) is None


def test_given_a_requeued_event_then_it_keeps_its_place_and_newer_events_wait_behind_it(q):
    """Risk: a retried event falls behind newer ones of the same customer."""
    q.publish("a", ev("1"))
    q.publish("a", ev("2"))
    d = q.consume(["a"])
    q.nack(d)
    assert drain(q) == ["1", "2"]


def test_given_an_event_in_flight_then_the_next_of_its_queue_waits_for_its_ack(q):
    q.publish("a", ev("1"))
    q.publish("a", ev("2"))
    d = q.consume(["a"])
    assert q.consume(["a"]) is None
    q.ack(d)
    assert q.consume(["a"]).id == "2"


def test_given_an_earlier_queue_that_holds_an_event_then_a_later_queue_is_not_served(q):
    """Risk: a chef's voice command waits behind a backlog of Zalo messages."""
    q.publish("b", ev("late"))
    assert q.consume(["a", "b"]).id == "late"  # a is empty: b is served
    q.publish("a", ev("first"))
    q.publish("b", ev("b2"))
    drained = drain(q, ("a", "b"))
    assert drained[0] == "first"


def test_given_an_earlier_queue_whose_event_is_in_flight_then_a_later_queue_is_not_served(q):
    q.publish("a", ev("1"))
    q.publish("b", ev("2"))
    q.consume(["a", "b"])
    assert q.consume(["a", "b"]) is None


def test_given_a_queue_not_listed_then_its_events_are_left_alone(q):
    q.publish("a", ev("1"))
    q.publish("other", ev("2"))
    assert drain(q, ("a",)) == ["1"]
    assert q.consume(["a"]) is None
    assert q.consume(["other"]).id == "2"


def test_given_a_blocked_consume_when_an_event_is_published_then_it_returns_at_once(q):
    """Risk: the consumer polls on a timer, so each message waits for the next tick."""
    got = []
    t = threading.Thread(target=lambda: got.append(q.consume(["a"], wait=5)))
    t.start()
    threading.Event().wait(0.05)
    q.publish("a", ev("1"))
    t.join(2)
    assert not t.is_alive() and got[0].id == "1"


def test_given_a_blocked_consume_when_nothing_comes_then_it_returns_none_after_the_wait(q):
    assert q.consume(["a"], wait=0.05) is None


# --- ack and nack ---------------------------------------------------------------------------------------------------


def test_given_an_ack_then_the_event_is_gone(q):
    q.publish("a", ev("1"))
    q.ack(q.consume(["a"]))
    assert q.consume(["a"]) is None and q.depth("a") == 0


def test_given_a_nack_without_requeue_then_the_event_is_dropped(q):
    q.publish("a", ev("1"))
    q.nack(q.consume(["a"]), requeue=False)
    assert q.consume(["a"]) is None


def test_given_a_requeue_then_an_earlier_holders_late_answer_is_refused(q):
    """Risk: an earlier holder's late ack is taken for the new holder's."""
    q.publish("a", ev("1"))
    first = q.consume(["a"])
    q.nack(first)
    second = q.consume(["a"])
    assert second is not first
    for late in (q.ack, q.nack):
        with pytest.raises(StateError):
            late(first)
    q.ack(second)


def test_given_an_acked_event_then_a_second_ack_is_refused(q):
    q.publish("a", ev("1"))
    d = q.consume(["a"])
    q.ack(d)
    with pytest.raises(StateError):
        q.ack(d)


# --- the event -------------------------------------------------------------------------------------------------------


def test_given_an_event_with_every_attribute_then_it_survives_json():
    e = ev("1", subject="s", traceparent="00-a-b-01", replyto="replies.voice")
    assert CloudEvent.from_dict(e.to_dict()) == e
    assert e.to_dict()["replyto"] == "replies.voice"


def test_given_an_event_with_attributes_the_queue_does_not_name_then_they_survive_json_unchanged():
    wire = {"specversion": "1.0", "id": "1", "source": "/s", "type": "t", "tracestate": "k=v", "dataschema": "/x.json"}
    assert CloudEvent.from_dict(wire).to_dict() == {**wire, "datacontenttype": "application/json"}


@pytest.mark.parametrize("name", ["data", "id", "Trace", "with-dash", "a" * 21, ""])
def test_given_an_extension_with_a_reserved_or_malformed_name_then_it_is_refused(name):
    with pytest.raises(ValueError):
        ev("1", extensions={name: "x"})


def test_given_an_event_with_extensions_when_published_then_the_consumer_gets_them_also_after_a_restart(rig):
    rig.q.publish("a", ev("1", extensions={"tracestate": "k=v", "priority": 3}))
    rig.restart()
    assert rig.q.consume(["a"]).extensions == {"tracestate": "k=v", "priority": 3}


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
        q.publish("a", ev(str(i), data=data))
        d = q.consume(["a"])
        assert d.data == data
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
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 6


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

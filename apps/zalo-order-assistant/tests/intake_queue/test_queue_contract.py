"""The intake queue port's contract (order-intake 2.design.md "Queue rules"), run on the SQLite queue and the
in-memory fake alike. A "restart" reopens the SQLite file in a new instance; the fake keeps its memory, which plays
the file.

Each test names the situation, the risk it protects against, and the order-intake criterion it verifies.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from datetime import datetime

import pytest

from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.events import VN_TZ
from zalo_order_assistant.intake_queue import (
    DEAD_LETTER,
    INTERRUPTED,
    SCHEMA_VERSION,
    Closed,
    IntakeEvent,
    Outcome,
    Record,
    SchemaVersionError,
    SqliteIntakeQueue,
    State,
    StateError,
)
from zalo_order_assistant.intake_queue.testing import InMemoryIntakeQueue

T0 = datetime(2026, 12, 13, 9, 0, tzinfo=VN_TZ)


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


def ev(id: str, channel: str = "zalo", data: object = None, **kw) -> IntakeEvent:
    return IntakeEvent(
        id=id,
        source=f"/channels/{channel}/g1",
        type=f"intake.{channel}.test.v1",
        time=T0,
        data={"text": f"secret {id}"} if data is None else data,
        **kw,
    )


@dataclass
class Rig:
    kind: str
    path: object
    clock: Clock = field(default_factory=Clock)
    handed: list[Record] = field(default_factory=list)
    q: object = None

    def open(self, max_attempts: int = 5):
        if self.kind == "sqlite":
            self.q = SqliteIntakeQueue(self.path, max_attempts=max_attempts, clock=self.clock)
        else:
            self.q = InMemoryIntakeQueue(max_attempts=max_attempts, clock=self.clock)
        for ch in ("zalo", "voice", "web"):
            self.q.subscribe(ch, self.handed.append)
        return self.q

    def restart(self):
        """A new process on the same store. The SQLite queue reopens its file; the fake keeps its memory."""
        if self.kind == "sqlite":
            self.q.shutdown()
            max_attempts = self.q.max_attempts
            self.q = SqliteIntakeQueue(self.path, max_attempts=max_attempts, clock=self.clock)
            for ch in ("zalo", "voice", "web"):
                self.q.subscribe(ch, self.handed.append)
        return self.q


@pytest.fixture(params=["sqlite", "memory"])
def rig(request, tmp_path):
    r = Rig(request.param, tmp_path / "data" / "intake.db")
    r.open()
    yield r
    r.q.shutdown()


@pytest.fixture
def q(rig):
    return rig.q


# --- main scenario --------------------------------------------------------------------------------------------------


def test_given_an_event_put_when_taken_then_every_attribute_and_the_data_come_back_unchanged(q):
    """Risk: the queue changes or loses part of the envelope or the text on the way through (1.1)."""
    e = ev("g1/1", subject="zalo:42", traceparent="00-" + "a" * 32 + "-" + "b" * 16 + "-01")
    rec, created = q.put(e)
    assert created and rec.state is State.QUEUED and rec.attempts == 0
    taken = q.take()
    assert taken is not None and taken.state is State.PROCESSING
    assert taken.event == e and taken.event.data == {"text": "secret g1/1"}
    assert (taken.line, taken.sent, taken.outcome) == (None, False, None)


def test_given_a_taken_event_when_settled_then_its_channel_gets_the_outcome_and_closing_erases_the_text(rig, q):
    """Risk: the outcome never reaches the channel, or message text stays on disk after the event is done (2.1, 2.3)."""
    q.put(ev("g1/1"))
    q.take()
    q.mark_sent("zalo", "g1/1", {"message": "secret line"})
    q.settle("zalo", "g1/1", Outcome("done", "", "order-1"))
    assert [(r.id, r.state, r.outcome) for r in rig.handed] == [("g1/1", State.SETTLED, Outcome("done", "", "order-1"))]
    q.close("zalo", "g1/1")
    rec = q.get("zalo", "g1/1")
    assert rec.state is State.CLOSED and rec.event.data is None and rec.line is None
    assert rec.event.time == T0 and rec.outcome == Outcome("done", "", "order-1")  # the audit fields stay (2.1)


def test_given_events_of_one_channel_then_they_are_taken_oldest_first(q):
    """Risk: a "reduce 1" is handled before the "add 2" written before it (zalo-intake 6.6)."""
    for i in range(3):
        q.put(ev(f"g1/{i}"))
    order = []
    while (rec := q.take()) is not None:
        order.append(rec.id)
        q.settle("zalo", rec.id, Outcome("done"))
    assert order == ["g1/0", "g1/1", "g1/2"]


# --- duplicates -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("stage", ["queued", "processing", "settled", "closed"])
def test_given_a_stored_event_when_the_same_channel_and_id_is_put_again_then_nothing_new_is_stored(q, stage):
    """Risk: a re-read message (restart, backfill) is handled twice and writes a second line (order-intake 1.2)."""
    q.put(ev("g1/1"))
    if stage != "queued":
        q.take()
    if stage in ("settled", "closed"):
        q.settle("zalo", "g1/1", Outcome("not_an_order", "receipt"))
    if stage == "closed":
        q.close("zalo", "g1/1")
    rec, created = q.put(ev("g1/1", data={"text": "other"}))
    assert not created and rec.state.value == stage
    taken = [r for r in iter(q.take, None)]
    assert [r.event.data for r in taken] == ([{"text": "secret g1/1"}] if stage == "queued" else [])


def test_given_the_same_id_on_two_channels_then_both_are_stored(q):
    """Risk: the duplicate check ignores the channel, so one channel's input hides another's."""
    assert q.put(ev("1", "zalo"))[1] and q.put(ev("1", "voice"))[1]


# --- take order -----------------------------------------------------------------------------------------------------


def test_given_a_voice_event_waiting_then_it_is_taken_before_older_events_of_other_channels(q):
    """Risk: the chef waits behind a Zalo backlog while the command's lease runs out (ADR-0019 rule 4)."""
    q.put(ev("z1"))
    q.put(ev("v1", "voice"))
    assert q.take().id == "v1"


def test_given_a_voice_event_waiting_for_its_retry_then_no_other_event_is_taken(rig, q):
    """Risk: a Zalo event uses up the voice command's deadline while it waits for a retry (ADR-0019 step 2)."""
    q.put(ev("v1", "voice"))
    q.put(ev("z1"))
    q.take()
    q.release("voice", "v1", delay=5, count_attempt=True)
    assert q.take() is None
    rig.clock.t += 5
    assert q.take().id == "v1"


def test_given_the_head_of_a_channel_is_in_flight_then_its_later_events_wait(q):
    """Risk: two events of one customer are handled at once and land in the wrong order."""
    q.put(ev("g1/1"))
    q.put(ev("g1/2"))
    q.take()
    assert q.take() is None


def test_given_a_released_event_then_it_keeps_its_place_and_is_taken_again_only_when_due(rig, q):
    """Risk: a retried event loses its place, so a later change of the same customer overtakes it (6.6)."""
    q.put(ev("g1/1"))
    q.put(ev("g1/2"))
    q.take()
    q.release("zalo", "g1/1", delay=4, count_attempt=False)
    rig.clock.t += 3.9
    assert q.take() is None
    rig.clock.t += 0.1
    assert q.take().id == "g1/1"


def test_given_one_channel_waits_for_a_retry_then_another_non_voice_channel_goes_on(rig, q):
    """Risk: one channel's retry blocks every other channel that is not voice."""
    q.put(ev("z1"))
    q.put(ev("w1", "web"))
    q.take()
    q.release("zalo", "z1", delay=5, count_attempt=False)
    assert q.take().id == "w1"


def test_given_nothing_was_put_then_take_returns_none(q):
    assert q.take() is None


# --- one consumer, voice first (order-intake 3.3, 3.4) ---------------------------------------------------------------


def test_given_a_voice_event_in_flight_then_no_zalo_event_is_taken_until_it_is_settled(q):
    """Risk: a Zalo event starts while the one voice event is still being handled, breaking voice first (3.3)."""
    q.put(ev("v1", "voice"))
    q.put(ev("z1"))
    assert q.take().id == "v1"
    assert q.take() is None and q.get("zalo", "z1").state is State.QUEUED
    q.settle("voice", "v1", Outcome("done"))
    assert q.take().id == "z1"


def test_given_a_voice_event_waiting_for_its_retry_then_nothing_is_taken_until_it_is_due(rig, q):
    """Risk: a Zalo event is taken while a voice command waits for its retry, using up its deadline (3.4)."""
    q.put(ev("v1", "voice"))
    q.put(ev("z1"))
    q.take()
    q.release("voice", "v1", delay=5, count_attempt=False)
    assert q.take() is None
    rig.clock.t += 5
    assert q.take().id == "v1"


def test_given_a_zalo_event_in_flight_when_a_voice_event_arrives_then_it_is_next_before_older_zalo_events(q):
    """Risk: the chef waits behind the whole Zalo backlog instead of the one message in progress (3.3)."""
    q.put(ev("z1"))
    q.put(ev("z2"))
    assert q.take().id == "z1"
    q.put(ev("v1", "voice"))
    q.settle("zalo", "z1", Outcome("done"))
    assert q.take().id == "v1"


@pytest.mark.parametrize("retry", [False, True])
def test_given_voice_has_no_consumer_then_its_leftover_event_is_skipped_untouched_and_zalo_goes_on(rig, q, retry):
    """Risk: voice is turned off while the file still holds a voice command, and Zalo intake stops silently behind
    it (order-intake 3.10)."""
    q.put(ev("v1", "voice"))
    if retry:  # released for a retry by the run that had voice on
        q.take()
        q.release("voice", "v1", delay=60, count_attempt=False)
    q.put(ev("z1"))
    q.put(ev("z2"))
    if not retry:  # without skip the voice event is the one handed out, never a Zalo event behind it
        assert q.take().id == "v1"
        q.release("voice", "v1", delay=60, count_attempt=False)
    assert q.take() is None  # without skip, the one lane holds Zalo behind voice
    assert q.take(skip=("voice",)).id == "z1"
    q.settle("zalo", "z1", Outcome("done"))
    assert q.take(skip=("voice",)).id == "z2"
    q.settle("zalo", "z2", Outcome("done"))
    assert q.take(skip=("voice",)) is None  # nor is the voice event itself taken
    v = q.get("voice", "v1")
    assert v.state is State.QUEUED and v.attempts == 0 and v.outcome is None  # kept as it was, for voice's return


# --- the answer for the source ----------------------------------------------------------------------------------------


def test_given_an_outcome_with_an_answer_then_its_channel_gets_it_and_closing_erases_it(rig, q):
    """Risk: the chef's result is lost before the ack, or a customer's name stays on disk after the ack (3.6, 2.3)."""
    answer = {"op": "set", "order_id": "o1", "customer_name": "Lê Hương", "quantity": 4, "delta": -3}
    q.put(ev("v1", "voice"))
    q.take()
    q.settle("voice", "v1", Outcome("done", "", "o1", answer))
    assert rig.handed[-1].outcome.result == answer
    q = rig.restart()
    assert q.get("voice", "v1").outcome.result == answer  # kept until the ack, across a restart
    q.close("voice", "v1")
    assert q.get("voice", "v1").outcome == Outcome("done", "", "o1")
    assert "Lê Hương" not in repr(Outcome("done", "", "o1", answer))  # never in a log line


# --- outcome statuses -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", list(OutcomeStatus))
def test_given_an_outcome_of_each_status_when_it_is_read_back_then_it_has_the_same_outcome_status(rig, q, status):
    """Risk: a status comes back as plain text or as another status, so a channel or the audit view gets the wrong
    answer after a restart (order-intake 2.design.md "Outcomes")."""
    q.put(ev("g1/1"))
    q.take()
    q.settle("zalo", "g1/1", Outcome(status, "reason"))
    q.import_closed([Closed(ev("g1/2", data=None), Outcome(status, "reason"))])
    assert rig.handed[-1].outcome.status is status
    q = rig.restart()
    for id_ in ("g1/1", "g1/2"):
        assert q.get("zalo", id_).outcome == Outcome(status, "reason")
        assert q.get("zalo", id_).outcome.status is status  # the member itself, not text that equals it


# --- attempts and dead letters --------------------------------------------------------------------------------------


def test_given_a_release_without_an_attempt_then_the_attempts_stay(q):
    """Risk: a systemic failure or a clean stop uses up attempts, so a good message is given up (6.3)."""
    q.put(ev("g1/1"))
    for _ in range(10):
        q.take()
        q.release("zalo", "g1/1", delay=0, count_attempt=False)
    assert q.get("zalo", "g1/1").attempts == 0 and q.get("zalo", "g1/1").state is State.QUEUED


def test_given_per_message_failures_when_the_last_attempt_fails_then_the_event_is_dead_lettered(rig, q):
    """Risk: one bad message retries for ever and blocks the queue (zalo-intake 6.4)."""
    q.put(ev("g1/1"))
    q.put(ev("g1/2"))
    for n in range(1, 5):
        q.take()
        rec = q.release("zalo", "g1/1", delay=0, count_attempt=True, reason="extractor: timeout")
        assert rec.attempts == n and rec.state is State.QUEUED
    q.take()
    rec = q.release("zalo", "g1/1", delay=0, count_attempt=True, reason="extractor: timeout")
    assert rec.state is State.SETTLED and rec.outcome == Outcome(DEAD_LETTER, "extractor: timeout")
    assert [r.id for r in rig.handed] == ["g1/1"]
    assert q.take().id == "g1/2"  # the queue moves on
    assert q.stats()["zalo"].dead_lettered == 1


# --- mark_sent ------------------------------------------------------------------------------------------------------


def test_given_a_line_marked_sent_when_the_event_is_released_then_the_next_take_returns_the_line(q):
    """Risk: a retried send asks the model again and writes a different line under the same key (1.5)."""
    q.put(ev("g1/1"))
    q.take()
    q.mark_sent("zalo", "g1/1", {"op": "add", "qty": 2})
    q.release("zalo", "g1/1", delay=0, count_attempt=False)
    rec = q.take()
    assert rec.line == {"op": "add", "qty": 2} and rec.sent


# --- restart --------------------------------------------------------------------------------------------------------


def test_given_an_event_put_when_the_process_restarts_then_it_is_still_there(rig, q):
    """Risk: a message read but not yet handled is lost when the shop's computer restarts (1.1)."""
    q.put(ev("g1/1"))
    q = rig.restart()
    q.recover()
    assert q.take().event.data == {"text": "secret g1/1"}


def test_given_an_unclean_exit_mid_event_when_restarted_then_one_attempt_is_counted_and_it_is_taken_again(rig, q):
    """Risk: an input that crashes the process is lost, or crashes it for ever (1.4)."""
    q.put(ev("g1/1"))
    q.take()
    q.mark_sent("zalo", "g1/1", {"op": "add"})
    q = rig.restart()
    assert q.recover().requeued == 1
    rec = q.take()
    assert rec.id == "g1/1" and rec.attempts == 1 and rec.line == {"op": "add"} and rec.sent


def test_given_a_clean_stop_released_the_event_when_restarted_then_no_attempt_is_counted(rig, q):
    """Risk: stopping the Assistant (Ctrl+C) uses up attempts and finally gives a good message up (1.3)."""
    q.put(ev("g1/1"))
    q.take()
    q.release("zalo", "g1/1", delay=0, count_attempt=False)
    q = rig.restart()
    assert q.recover().requeued == 0
    assert q.take().attempts == 0


def test_given_an_event_that_crashes_every_start_then_it_is_dead_lettered_after_the_last_attempt(rig):
    """Risk: a poison message stops the queue for ever (1.4)."""
    q = rig.open(max_attempts=3)
    q.put(ev("g1/1"))
    q.put(ev("g1/2"))
    for _ in range(2):
        q.take()
        q = rig.restart()
        q.recover()
    q.take()
    q = rig.restart()
    assert q.recover().dead_lettered == 1
    dead = q.get("zalo", "g1/1")
    assert dead.outcome == Outcome(DEAD_LETTER, INTERRUPTED)
    assert dead.attempts == 3  # the last unclean exit is counted too (1.4)
    assert q.take().id == "g1/2"


def test_given_a_settled_event_not_closed_when_restarted_then_it_is_handed_to_its_channel_again(rig, q):
    """Risk: a crash between settle and close leaves the event open for ever and its text on disk."""
    q.put(ev("g1/1"))
    q.take()
    q.settle("zalo", "g1/1", Outcome("done"))
    rig.handed.clear()
    q = rig.restart()
    assert q.recover().redelivered == 1
    assert [r.id for r in rig.handed] == ["g1/1"]
    q.close("zalo", "g1/1")
    q.close("zalo", "g1/1")  # closing twice is harmless (a handler may run again after a crash)
    assert q.get("zalo", "g1/1").state is State.CLOSED


# --- wrong use ------------------------------------------------------------------------------------------------------


def test_given_an_event_not_in_flight_then_settle_mark_sent_and_release_refuse(q):
    """Risk: a stale result settles an event the consumer is no longer handling."""
    q.put(ev("g1/1"))
    with pytest.raises(StateError):
        q.settle("zalo", "g1/1", Outcome("done"))
    with pytest.raises(StateError):
        q.mark_sent("zalo", "g1/1", {})
    with pytest.raises(StateError):
        q.release("zalo", "g1/1", delay=0, count_attempt=False)
    with pytest.raises(StateError):
        q.close("zalo", "g1/1")
    with pytest.raises(StateError):
        q.settle("zalo", "nope", Outcome("done"))


@pytest.mark.parametrize(
    "kw",
    [{"id": ""}, {"type": ""}, {"source": "zalo"}, {"source": "/other/zalo"}, {"time": datetime(2026, 1, 1)}],
)
def test_given_an_envelope_that_is_not_a_valid_cloudevent_then_it_is_refused(kw):
    """Risk: an event with no channel or key enters the queue and can never be routed or de-duplicated."""
    base = {"id": "1", "source": "/channels/zalo/g1", "type": "t"}
    with pytest.raises(ValueError):
        IntakeEvent(**(base | kw))


def test_given_any_json_data_then_the_queue_stores_it_without_reading_it(q):
    """Risk: the queue depends on what a channel puts in `data` (ADR-0019: the queue never reads it)."""
    for i, data in enumerate([[1, 2], "text", {"nested": {"a": [None, True]}}, 3.5]):
        q.put(ev(f"g1/{i}", data=data))
        assert q.take().event.data == data
        q.settle("zalo", f"g1/{i}", Outcome("done"))


# --- import and stats -----------------------------------------------------------------------------------------------


def test_given_keys_handled_before_the_queue_when_imported_then_a_re_read_is_a_duplicate(q):
    """Risk: moving from the old acked store to the queue re-sends every message of the backfill (2.5)."""
    items = [Closed(ev("g1/1", data=None), Outcome("done")), Closed(ev("g1/2"), Outcome("skipped", "own message"))]
    assert q.import_closed(items) == 2
    assert q.import_closed(items) == 0  # running it again imports nothing
    assert not q.put(ev("g1/1"))[1]
    rec = q.get("zalo", "g1/2")
    assert rec.state is State.CLOSED and rec.event.data is None and rec.outcome == Outcome("skipped", "own message")


def test_stats_count_each_channel_by_state_with_the_ages_of_the_oldest(rig, q):
    """Risk: a backlog, a stuck answer or dead letters go unseen (ADR-0019 rule 9)."""
    q.put(ev("z1"))
    q.put(ev("z2"))
    q.put(ev("v1", "voice"))
    rig.clock.t += 10
    q.take()  # v1
    q.settle("voice", "v1", Outcome("done"))  # not closed: its channel has not answered yet
    q.take()  # z1
    s = q.stats()
    assert (s["zalo"].queued, s["zalo"].processing, s["zalo"].open) == (1, 1, 2)
    assert s["zalo"].oldest_open_age_seconds == 10
    assert (s["voice"].settled_unclosed, s["voice"].oldest_unclosed_age_seconds) == (1, 0)
    q.settle("zalo", "z1", Outcome("done"))
    q.close("zalo", "z1")
    assert q.stats()["zalo"].closed == 1


# --- SQLite only ----------------------------------------------------------------------------------------------------


def test_given_the_sqlite_file_then_only_its_owner_can_read_it(tmp_path):
    """Risk: message text on the shop's disk is readable by other users (Q-SEC-10)."""
    path = tmp_path / "data" / "intake.db"
    q = SqliteIntakeQueue(path)
    q.put(ev("g1/1"))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    q.shutdown()


def test_given_an_existing_file_readable_by_others_when_opened_then_it_is_tightened_to_its_owner(tmp_path):
    """Risk: a queue file copied or created with a loose mode keeps exposing message text (Q-SEC-10)."""
    path = tmp_path / "intake.db"
    path.touch()
    os.chmod(path, 0o644)
    q = SqliteIntakeQueue(path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    q.shutdown()


def test_given_a_new_file_then_it_is_stamped_with_the_schema_version_and_reopening_keeps_the_data(tmp_path):
    """Risk: the schema is applied again over a file that already has it, failing start or losing events (1.3)."""
    import sqlite3

    path = tmp_path / "intake.db"
    q = SqliteIntakeQueue(path)
    q.put(ev("g1/1"))
    q.shutdown()
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    q = SqliteIntakeQueue(path)
    assert q.get("zalo", "g1/1").state is State.QUEUED
    q.shutdown()


def test_given_a_file_of_schema_1_when_opened_then_it_is_migrated_forward_and_keeps_its_events(tmp_path):
    """Risk: the slice 2 upgrade loses the events waiting in a slice 1 file, or cannot store a voice answer (1.1)."""
    import sqlite3

    from zalo_order_assistant.intake_queue._sqlite import MIGRATIONS

    path = tmp_path / "intake.db"
    db = sqlite3.connect(path)
    db.executescript(f"{MIGRATIONS[0]}\nPRAGMA user_version = 1;")
    db.execute(
        "INSERT INTO events (channel, id, source, type, time, data, state, put_at)"
        " VALUES ('zalo', 'g1/1', '/channels/zalo/g1', 'intake.zalo.test.v1', ?, '{\"text\": \"x\"}', 'queued', 1)",
        (T0.isoformat(),),
    )
    db.commit()
    db.close()
    q = SqliteIntakeQueue(path)
    rec = q.take()
    assert rec.id == "g1/1" and rec.event.data == {"text": "x"}
    q.settle("zalo", "g1/1", Outcome("done", "", "o1", {"order_id": "o1"}))
    assert q.get("zalo", "g1/1").outcome.result == {"order_id": "o1"}
    q.shutdown()
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2


def test_given_a_file_from_a_newer_schema_when_opened_then_it_is_refused_and_left_unchanged(tmp_path):
    """Risk: an older Assistant writes into a newer file's schema and corrupts it after a downgrade."""
    import sqlite3

    path = tmp_path / "intake.db"
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    db.close()
    with pytest.raises(SchemaVersionError, match=f"schema version {SCHEMA_VERSION + 1}"):
        SqliteIntakeQueue(path)
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION + 1
    assert db.execute("SELECT name FROM sqlite_master").fetchall() == []
    db.close()


def test_given_a_closed_event_then_its_text_is_not_left_in_the_sqlite_file(tmp_path):
    """Risk: erased text can still be read from free pages of the file (2.3, Q-SEC-10)."""
    path = tmp_path / "intake.db"
    q = SqliteIntakeQueue(path)
    q.put(ev("g1/1", data={"text": "Mai đặt 2 phần SECRETMARK"}))
    q.take()
    q.mark_sent("zalo", "g1/1", {"message": "SECRETMARK line"})
    q.settle("zalo", "g1/1", Outcome("done"))
    q.close("zalo", "g1/1")
    q.shutdown()
    assert b"SECRETMARK" not in path.read_bytes()


def test_given_settled_events_then_the_audit_view_lists_those_that_made_no_order(tmp_path):
    """Risk: the owner can no longer find the messages that made no order (order-intake 2.1)."""
    import sqlite3

    path = tmp_path / "intake.db"
    q = SqliteIntakeQueue(path)
    for i, status in enumerate(["done", "not_an_order", "skipped"]):
        q.put(ev(f"g1/{i}"))
        q.take()
        q.settle("zalo", f"g1/{i}", Outcome(status, "receipt" if status == "not_an_order" else ""))
    rows = sqlite3.connect(path).execute("SELECT key, sent_at, reason, status FROM audit ORDER BY key").fetchall()
    assert rows == [("g1/1", T0.isoformat(), "receipt", "not_an_order"), ("g1/2", T0.isoformat(), "", "skipped")]
    q.shutdown()


def test_given_an_outcome_of_each_status_then_the_sqlite_file_stores_its_text(tmp_path):
    """Risk: the stored status text changes, so the audit view, the owner's queries and older Assistants no longer
    read it (ADR-0020 "What must not change")."""
    import sqlite3

    path = tmp_path / "intake.db"
    q = SqliteIntakeQueue(path)
    for status in OutcomeStatus:
        q.put(ev(status.value))
        q.take()
        q.settle("zalo", status.value, Outcome(status, "reason"))
    q.shutdown()
    db = sqlite3.connect(path)
    rows = db.execute("SELECT id, status, typeof(status) FROM events ORDER BY seq").fetchall()
    audit = db.execute("SELECT status FROM audit ORDER BY key").fetchall()
    db.close()
    assert rows == [
        ("done", "done", "text"),
        ("skipped", "skipped", "text"),
        ("not_an_order", "not_an_order", "text"),
        ("not_applied", "not_applied", "text"),
        ("failed", "failed", "text"),
        ("retry_cap", "retry_cap", "text"),
    ]
    assert sorted(s for (s,) in audit) == ["failed", "not_an_order", "not_applied", "retry_cap", "skipped"]


def test_given_a_stored_status_this_assistant_does_not_know_when_it_is_read_then_it_fails_loudly(tmp_path):
    """Risk: a status written by a newer Assistant or by hand is passed on as if it were known, and a channel answers
    its source from a status no code handles."""
    import sqlite3

    path = tmp_path / "intake.db"
    q = SqliteIntakeQueue(path)
    q.put(ev("g1/1"))
    q.take()
    q.settle("zalo", "g1/1", Outcome(OutcomeStatus.DONE))
    db = sqlite3.connect(path)
    db.execute("UPDATE events SET status = 'dead_letter' WHERE id = 'g1/1'")
    db.commit()
    db.close()
    with pytest.raises(ValueError, match="'dead_letter' is not a valid OutcomeStatus"):
        q.get("zalo", "g1/1")
    q.shutdown()

"""The Zalo adapter (order-intake 2.design.md "Zalo channel"): the envelope it enqueues, what it carries, and the
move of the old acked and audit stores into the queue and the journal."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from assistant.channels.zalo import ZaloChannel, import_legacy_stores
from assistant.contracts import reader_state
from assistant.contracts.outcome import Outcome
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.contracts.queues import READER_STATE
from assistant.contracts.reader_state import READER_STATE_V1, to_state
from assistant.contracts.zalo_message import MESSAGE_V1, conversation_key, to_event, to_message
from assistant.events import VN_TZ, Message, MessageReceived, ReaderState, ReaderStatus
from assistant.intake_queue import CloudEvent, QueueUnavailable, open_queue
from assistant.intake_queue.testing import InMemoryEventQueue
from assistant.journal import MemoryJournalStore, SqliteJournalStore

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=VN_TZ).timestamp()
INBOX = "inbox.zalo"

SENT = datetime(2026, 12, 13, 9, 30, tzinfo=VN_TZ)
TP = "00-" + "1" * 32 + "-" + "2" * 16 + "-01"
TITLE = "Bếp Phương Bắc - Đặt cơm"


def msg(key: str = "g8209/1765593000000_42", **kw) -> Message:
    base = {"chat": TITLE, "sender": "Mai", "is_self": False, "text": "mai 2 phần", "sent_at": SENT, "sender_id": "42"}
    return Message(key=key, **(base | kw))


class Rec:
    def __init__(self) -> None:
        self.events: list[object] = []

    def notify(self, e) -> None:
        self.events.append(e)


# --- envelope -------------------------------------------------------------------------------------------------------


def test_given_a_message_then_the_event_carries_the_zalo_attributes():
    """Risk: the key, the created time or the customer binding is lost on the way into the queue."""
    e = to_event(msg(), TP)
    assert (e.id, e.source, e.type, e.time, e.subject, e.traceparent) == (
        "g8209/1765593000000_42",
        "/channels/zalo/g8209",
        MESSAGE_V1,
        SENT,
        "zalo:42",
        TP,
    )
    assert e.replyto is None  # the Assistant never answers on Zalo (ADR-0011)
    assert e.specversion == "1.0" and e.datacontenttype == "application/json"
    assert e.data == {"text": "mai 2 phần", "sender": "Mai", "is_self": False}


def test_given_any_message_then_the_source_never_holds_the_groups_title():
    """Risk: a renamed group changes the source, or its title (with names in it) reaches logs and spans."""
    e = to_event(msg(), TP)
    assert TITLE not in str(e.to_dict()) and "Bếp" not in e.source


def test_given_a_conversation_key_with_reserved_characters_then_it_is_percent_encoded_as_one_segment():
    """Risk: a key with '/', '?' or spaces breaks the source's path or names another channel."""
    e = to_event(msg(key="g 1/a?b/1765593000000_42"), TP)
    assert e.source == "/channels/zalo/g%201%2Fa%3Fb"


def test_given_an_own_message_then_it_has_no_subject():
    """Risk: the owner's account becomes the customer of an order typed for someone else (preorder 5.1)."""
    assert to_event(msg(is_self=True, sender_id=""), TP).subject is None


def test_given_an_event_when_unwrapped_then_the_same_message_comes_back_without_the_title():
    m = to_message(to_event(msg(), TP))
    assert (m.key, m.sender, m.is_self, m.text, m.sent_at, m.sender_id) == (
        "g8209/1765593000000_42",
        "Mai",
        False,
        "mai 2 phần",
        SENT,
        "42",
    )
    assert m.chat == ""


@pytest.mark.parametrize(
    "event",
    [
        CloudEvent(
            id="g1/1", source="/channels/zalo/g1", type="intake.voice.command.v1", time=SENT, data={"text": "x"}
        ),
        CloudEvent(id="g1/1", source="/channels/zalo/g1", type=MESSAGE_V1, data={"text": "x"}),
        CloudEvent(id="g1/1", source="/channels/zalo/g1", type=MESSAGE_V1, time=SENT, data={"sender": "x"}),
    ],
)
def test_given_an_event_that_is_not_a_zalo_message_then_unwrapping_refuses_it(event):
    with pytest.raises(ValueError):
        to_message(event)


def test_given_a_key_without_a_conversation_then_it_is_refused():
    with pytest.raises(ValueError):
        conversation_key("1765593000000_42")


# --- channel --------------------------------------------------------------------------------------------------------


def test_given_a_message_then_it_is_published_to_the_zalo_inbox_with_a_trace():
    """Risk: a message is lost between the reader and the queue (order-intake 1.1)."""
    q = InMemoryEventQueue()
    ch = ZaloChannel(q)
    ch.notify(MessageReceived(msg()))
    assert q.depth(INBOX) == 1 and q.depth(READER_STATE) == 0  # nothing is woken: the consumer waits in `consume`
    d = q.consume([INBOX])
    assert d.id == "g8209/1765593000000_42" and d.traceparent.startswith("00-")


def test_given_a_message_read_twice_then_it_is_published_twice():
    """The queue keeps no keys: a re-read after a restart is handled again, and the ledger's idempotency key makes its
    line a replay, not a second line."""
    q = InMemoryEventQueue()
    ch = ZaloChannel(q)
    ch.notify(MessageReceived(msg()))
    ch.notify(MessageReceived(msg()))
    assert q.depth(INBOX) == 2


def test_given_a_reader_state_then_it_is_published_to_the_reader_state_queue_with_a_trace():
    """Risk: a state reaches the runner by a side path, or lands among the messages."""
    q = InMemoryEventQueue()
    ZaloChannel(q).notify(ReaderState(ReaderStatus.LOGIN_REQUIRED))
    assert q.depth(INBOX) == 0 and q.depth(READER_STATE) == 1
    d = q.consume([READER_STATE])
    assert to_state(d) == ReaderState(ReaderStatus.LOGIN_REQUIRED) and d.traceparent.startswith("00-")


def test_given_the_same_state_twice_then_both_are_published():
    """Risk: READY, LOGIN_REQUIRED, READY shares a key, and a later state is taken for a repeat."""
    q = InMemoryEventQueue()
    ch = ZaloChannel(q)
    ch.notify(ReaderState(ReaderStatus.READY))
    ch.notify(ReaderState(ReaderStatus.READY))
    assert q.depth(READER_STATE) == 2
    first, second = q.events(READER_STATE)
    assert first.id != second.id


def test_given_a_fatal_state_then_the_event_says_so():
    state = ReaderState(ReaderStatus.BROWSER_FAILED, fatal=True)
    assert to_state(reader_state.to_event(state, TP)) == state


@pytest.mark.parametrize(
    "event",
    [
        CloudEvent(id="1", source="/s", type="other", data={"state": "READY", "fatal": False}),
        CloudEvent(id="1", source="/s", type=READER_STATE_V1, data=None),
        CloudEvent(id="1", source="/s", type=READER_STATE_V1, data={"state": "NOPE", "fatal": False}),
        CloudEvent(id="1", source="/s", type=READER_STATE_V1, data={"state": "READY"}),
    ],
)
def test_given_an_event_that_is_not_a_reader_state_then_unwrapping_refuses_it(event):
    with pytest.raises(ValueError):
        to_state(event)


# --- the old stores -------------------------------------------------------------------------------------------------


def old_stores(tmp_path):
    acked, audit = tmp_path / "acked.db", tmp_path / "audit.db"
    db = sqlite3.connect(acked)
    db.execute("CREATE TABLE acked (key TEXT PRIMARY KEY)")
    db.executemany(
        "INSERT INTO acked VALUES (?)",
        [("g1/1765593000000_42",), ("g1/1765593060000_43",), ("g1/1765593120000_h9",), ("nokey",)],
    )
    db.commit()
    db.close()
    db = sqlite3.connect(audit)
    db.execute(
        "CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, sent_at TEXT NOT NULL,"
        " reason TEXT NOT NULL, status TEXT NOT NULL, recorded_at TEXT NOT NULL)"
    )
    rows = [
        (
            "g1/1765593060000_43",
            "2026-12-13T09:31:00+07:00",
            "model: receipt",
            "not_an_order",
            "2026-12-13T02:31:05+00:00",
        ),
        ("g1/1765593120000_h9", "2026-12-13T09:32:00+07:00", "extractor: x", "failed", "2026-12-13T02:32:05+00:00"),
        ("g1/1765593120000_h9", "2026-12-13T09:32:00+07:00", "own message", "skipped", "2026-12-13T02:33:05+00:00"),
        ("g1/1765599999999_77", "2026-12-13T11:00:00+07:00", "receipt", "not_an_order", "2026-12-13T04:00:05+00:00"),
    ]
    db.executemany("INSERT INTO audit (key, sent_at, reason, status, recorded_at) VALUES (?, ?, ?, ?, ?)", rows)
    db.commit()
    db.close()
    return acked, audit


def memory(tmp_path=None):
    return None, MemoryJournalStore()


def load(q, journal, acked, audit):
    return import_legacy_stores(journal, acked, audit, clock=lambda: NOW)


def test_given_the_old_stores_when_imported_then_each_acked_key_is_a_journal_row_with_its_audit_row(tmp_path):
    """Risk: moving to the journal loses the owner's audit log."""
    acked, audit = old_stores(tmp_path)
    path = tmp_path / "intake.db"
    open_queue(path).shutdown()  # the file, migrated
    journal = SqliteJournalStore(path)
    assert load(None, journal, acked, audit) == 3  # "nokey" is not a Zalo message key
    rows = sqlite3.connect(path).execute("SELECT key, sent_at, reason, status, recorded_at FROM audit ORDER BY key")
    assert rows.fetchall() == [
        (
            "g1/1765593060000_43",
            "2026-12-13T09:31:00+07:00",
            "model: receipt",
            "not_an_order",
            "2026-12-13T02:31:05+00:00",
        ),
        ("g1/1765593120000_h9", "2026-12-13T09:32:00+07:00", "own message", "skipped", "2026-12-13T02:33:05+00:00"),
    ]
    done = sqlite3.connect(path).execute("SELECT status FROM journal WHERE key = 'g1/1765593000000_42'")
    assert done.fetchone() == ("done",)
    assert load(None, journal, acked, audit) == 0  # safe at every start


def test_given_no_old_stores_then_nothing_is_imported(tmp_path):
    q, journal = memory()
    assert load(q, journal, tmp_path / "acked.db", tmp_path / "audit.db") == 0
    assert journal.rows == {}


def test_given_an_acked_store_without_an_audit_log_then_every_key_is_done(tmp_path):
    acked, _ = old_stores(tmp_path)
    q, journal = memory()
    assert load(q, journal, acked, tmp_path / "missing.db") == 3
    reported, _ = journal.rows[("zalo", "g1/1765593060000_43")]
    assert reported.outcome == Outcome(OutcomeStatus.DONE)
    assert reported.sent_at == datetime(2025, 12, 13, 9, 31, tzinfo=VN_TZ)  # read from the key (ms since 1970)


def test_given_old_stores_in_a_folder_with_a_space_hash_and_question_mark_then_they_are_imported(tmp_path):
    """Risk: a shop folder name with URI characters makes the read-only open fail, and the Assistant cannot start."""
    folder = tmp_path / "Bếp shop #1 ?old"
    folder.mkdir()
    acked, audit = old_stores(folder)
    q, journal = memory()
    assert load(q, journal, acked, audit) == 3
    reported, _ = journal.rows[("zalo", "g1/1765593060000_43")]
    assert reported.outcome == Outcome(OutcomeStatus.NOT_AN_ORDER, "model: receipt")


def test_given_an_audit_row_with_a_time_without_offset_then_that_key_is_skipped_with_a_log_line(tmp_path, caplog):
    """Risk: one malformed row of the old audit log stops the Assistant from starting (order-intake 1.2)."""
    acked, audit = old_stores(tmp_path)
    db = sqlite3.connect(audit)
    db.execute(
        "INSERT INTO audit (key, sent_at, reason, status, recorded_at) VALUES (?, ?, ?, ?, ?)",
        ("g1/1765593000000_42", "2026-12-13T09:30:00", "receipt", "not_an_order", "2026-12-13T02:30:05+00:00"),
    )
    db.commit()
    db.close()
    q, journal = memory()
    with caplog.at_level("WARNING"):
        assert load(q, journal, acked, audit) == 2
    assert ("zalo", "g1/1765593000000_42") not in journal.rows
    assert journal.rows[("zalo", "g1/1765593060000_43")][0].outcome == Outcome(
        OutcomeStatus.NOT_AN_ORDER, "model: receipt"
    )
    assert "legacy_row_skipped reason=malformed_audit_row" in caplog.text
    assert "1765593000000" not in caplog.text  # the log line carries no key


def test_given_an_audit_row_with_a_status_the_queue_does_not_know_then_that_key_is_skipped_with_a_log_line(
    tmp_path, caplog
):
    """Risk: an unknown status is copied into the journal, where reading it back fails at every re-read of the
    message, and the Zalo reader stops (order-intake 1.2)."""
    acked, audit = old_stores(tmp_path)
    db = sqlite3.connect(audit)
    db.execute(
        "INSERT INTO audit (key, sent_at, reason, status, recorded_at) VALUES (?, ?, ?, ?, ?)",
        ("g1/1765593000000_42", "2026-12-13T09:30:00+07:00", "x", "dead_letter", "2026-12-13T02:30:05+00:00"),
    )
    db.commit()
    db.close()
    q, journal = memory()
    with caplog.at_level("WARNING"):
        assert load(q, journal, acked, audit) == 2
    assert "legacy_row_skipped reason=malformed_audit_row" in caplog.text


# --- a queue that cannot be reached (ADR-0026) ------------------------------------------------------------------------


class Flaky(InMemoryEventQueue):
    """A queue whose publish fails with `QueueUnavailable` the first `fail` times."""

    def __init__(self, fail: int) -> None:
        super().__init__()
        self.fail = fail
        self.tries = 0

    def publish(self, queue, event) -> None:
        self.tries += 1
        if self.tries <= self.fail:
            raise QueueUnavailable("event queue publish: HTTP 503")
        super().publish(queue, event)


def test_given_the_queue_is_out_of_reach_when_a_message_is_read_then_it_is_published_when_the_queue_is_back():
    """Risk: a network blip loses the message, or ends the reader's thread, so Zalo stops being read."""
    q, waits = Flaky(fail=2), []
    ZaloChannel(q, wait=lambda s: waits.append(s) or False).notify(MessageReceived(msg()))
    assert [e.id for e in q.events(INBOX)] == ["g8209/1765593000000_42"]
    assert waits == [2.0, 4.0]  # the Assistant's one retry delay, doubling


def test_given_the_queue_stays_out_of_reach_when_the_channel_is_stopped_then_the_wait_ends_and_nothing_is_published():
    """Risk: a stop hangs for as long as the network is down."""
    q = Flaky(fail=99)
    ZaloChannel(q, wait=lambda s: True).notify(MessageReceived(msg()))
    assert q.events(INBOX) == [] and q.tries == 1


def test_given_a_reader_state_when_the_queue_is_out_of_reach_then_it_is_tried_again_like_a_message():
    q = Flaky(fail=1)
    ZaloChannel(q, wait=lambda s: False).notify(ReaderState(ReaderStatus.READY))
    assert len(q.events(READER_STATE)) == 1


def test_given_a_waiting_publish_when_the_channel_stops_then_it_returns_at_once():
    """Risk: the real wait ignores the stop, so the Assistant cannot be stopped during an outage."""
    import threading

    channel = ZaloChannel(Flaky(fail=99))
    t = threading.Thread(target=lambda: channel.notify(MessageReceived(msg())))
    t.start()
    threading.Event().wait(0.05)
    channel.stop()
    t.join(2)
    assert not t.is_alive()

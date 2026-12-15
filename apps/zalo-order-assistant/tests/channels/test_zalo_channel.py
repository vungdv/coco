"""The Zalo channel (order-intake 2.design.md "Zalo channel"): the envelope it puts, what it carries, and the move of
the old acked and audit stores into the queue."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from zalo_order_assistant.channels.zalo import ZaloChannel, import_legacy_stores
from zalo_order_assistant.contracts.zalo_message import MESSAGE_V1, conversation_key, to_event, to_message
from zalo_order_assistant.events import VN_TZ, EventQueued, Message, MessageReceived, ReaderState, ReaderStatus
from zalo_order_assistant.intake_queue import IntakeEvent, Outcome, SqliteIntakeQueue, State
from zalo_order_assistant.intake_queue.testing import InMemoryIntakeQueue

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
    assert e.channel == "zalo" and e.specversion == "1.0" and e.datacontenttype == "application/json"
    assert e.data == {"text": "mai 2 phần", "sender": "Mai", "is_self": False}


def test_given_any_message_then_the_source_never_holds_the_groups_title():
    """Risk: a renamed group changes the source, or its title (with names in it) reaches logs and spans."""
    e = to_event(msg(), TP)
    assert TITLE not in str(e.to_dict()) and "Bếp" not in e.source


def test_given_a_conversation_key_with_reserved_characters_then_it_is_percent_encoded_as_one_segment():
    """Risk: a key with '/', '?' or spaces breaks the source's path or names another channel."""
    e = to_event(msg(key="g 1/a?b/1765593000000_42"), TP)
    assert e.source == "/channels/zalo/g%201%2Fa%3Fb" and e.channel == "zalo"


def test_given_an_own_message_then_it_has_no_subject():
    """Risk: the owner's account becomes the customer of an order typed for someone else (zalo-intake 5.1)."""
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
        IntakeEvent(
            id="g1/1", source="/channels/zalo/g1", type="intake.voice.command.v1", time=SENT, data={"text": "x"}
        ),
        IntakeEvent(id="g1/1", source="/channels/zalo/g1", type=MESSAGE_V1, data={"text": "x"}),
        IntakeEvent(id="g1/1", source="/channels/zalo/g1", type=MESSAGE_V1, time=SENT, data={"sender": "x"}),
    ],
)
def test_given_an_event_that_is_not_a_zalo_message_then_unwrapping_refuses_it(event):
    with pytest.raises(ValueError):
        to_message(event)


def test_given_a_key_without_a_conversation_then_it_is_refused():
    with pytest.raises(ValueError):
        conversation_key("1765593000000_42")


# --- channel --------------------------------------------------------------------------------------------------------


def test_given_a_read_message_then_it_is_put_once_and_the_consumer_is_told_once():
    """Risk: a re-read wakes the consumer for nothing, or a message is put twice (order-intake 1.2)."""
    q, consumer = InMemoryIntakeQueue(), Rec()
    ch = ZaloChannel(q, consumer)
    ch.notify(MessageReceived(msg()))
    ch.notify(MessageReceived(msg()))
    assert consumer.events == [EventQueued()]
    assert q.get("zalo", "g8209/1765593000000_42").state is State.QUEUED and ch.contains("g8209/1765593000000_42")
    assert q.get("zalo", "g8209/1765593000000_42").event.traceparent.startswith("00-")


def test_given_a_reader_state_then_it_is_passed_to_the_consumer():
    q, consumer = InMemoryIntakeQueue(), Rec()
    ZaloChannel(q, consumer).notify(ReaderState(ReaderStatus.LOGIN_REQUIRED))
    assert consumer.events == [ReaderState(ReaderStatus.LOGIN_REQUIRED)]


def test_given_a_settled_event_then_the_channel_closes_it_and_its_text_is_erased():
    """Risk: message text stays stored after its outcome is recorded (least data)."""
    q = InMemoryIntakeQueue()
    ZaloChannel(q, Rec()).notify(MessageReceived(msg()))
    q.take()
    q.settle("zalo", "g8209/1765593000000_42", Outcome("not_an_order", "receipt"))
    rec = q.get("zalo", "g8209/1765593000000_42")
    assert rec.state is State.CLOSED and rec.event.data is None and rec.outcome.reason == "receipt"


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


def test_given_the_old_stores_when_imported_then_each_acked_key_is_a_closed_event_with_its_audit_fields(tmp_path):
    """Risk: moving to the queue re-sends every message of the backfill, or loses the owner's audit log."""
    acked, audit = old_stores(tmp_path)
    q = SqliteIntakeQueue(tmp_path / "intake.db")
    assert import_legacy_stores(q, acked, audit) == 3  # "nokey" is not a Zalo message key
    done = q.get("zalo", "g1/1765593000000_42")
    assert done.state is State.CLOSED and done.outcome == Outcome("done")
    assert done.event.time == datetime(2025, 12, 13, 9, 30, tzinfo=VN_TZ)  # read from the key (ms since 1970)
    assert q.get("zalo", "g1/1765593060000_43").outcome == Outcome("not_an_order", "model: receipt")
    assert q.get("zalo", "g1/1765593120000_h9").outcome == Outcome("skipped", "own message")  # its latest row
    assert q.get("zalo", "g1/1765599999999_77") is None  # never acked: read and handled again, as before
    rows = sqlite3.connect(tmp_path / "intake.db").execute(
        "SELECT key, sent_at, reason, status, recorded_at FROM audit ORDER BY key"
    )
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
    assert import_legacy_stores(q, acked, audit) == 0  # safe at every start
    assert not q.put(to_event(msg(key="g1/1765593000000_42"), TP))[1]  # a re-read writes nothing
    q.shutdown()


def test_given_no_old_stores_then_nothing_is_imported(tmp_path):
    q = InMemoryIntakeQueue()
    assert import_legacy_stores(q, tmp_path / "acked.db", tmp_path / "audit.db") == 0


def test_given_an_acked_store_without_an_audit_log_then_every_key_is_done(tmp_path):
    acked, _ = old_stores(tmp_path)
    q = InMemoryIntakeQueue()
    assert import_legacy_stores(q, acked, tmp_path / "missing.db") == 3
    assert q.get("zalo", "g1/1765593060000_43").outcome == Outcome("done")


def test_given_old_stores_in_a_folder_with_a_space_hash_and_question_mark_then_they_are_imported(tmp_path):
    """Risk: a shop folder name with URI characters makes the read-only open fail, and the Assistant cannot start."""
    folder = tmp_path / "Bếp shop #1 ?old"
    folder.mkdir()
    acked, audit = old_stores(folder)
    q = InMemoryIntakeQueue()
    assert import_legacy_stores(q, acked, audit) == 3
    assert q.get("zalo", "g1/1765593060000_43").outcome == Outcome("not_an_order", "model: receipt")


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
    q = InMemoryIntakeQueue()
    with caplog.at_level("WARNING"):
        assert import_legacy_stores(q, acked, audit) == 2
    assert q.get("zalo", "g1/1765593000000_42") is None
    assert q.get("zalo", "g1/1765593060000_43").outcome == Outcome("not_an_order", "model: receipt")
    assert "legacy_row_skipped reason=malformed_audit_row" in caplog.text
    assert "1765593000000" not in caplog.text  # the log line carries no key


def test_given_an_audit_row_with_a_status_the_queue_does_not_know_then_that_key_is_skipped_with_a_log_line(
    tmp_path, caplog
):
    """Risk: an unknown status is copied into the queue file, where reading it back fails at every re-read of the
    message, and the Zalo reader stops (order-intake 1.2)."""
    acked, audit = old_stores(tmp_path)
    db = sqlite3.connect(audit)
    db.execute(
        "INSERT INTO audit (key, sent_at, reason, status, recorded_at) VALUES (?, ?, ?, ?, ?)",
        ("g1/1765593000000_42", "2026-12-13T09:30:00+07:00", "x", "dead_letter", "2026-12-13T02:30:05+00:00"),
    )
    db.commit()
    db.close()
    q = SqliteIntakeQueue(tmp_path / "intake.db")
    with caplog.at_level("WARNING"):
        assert import_legacy_stores(q, acked, audit) == 2
    assert q.get("zalo", "g1/1765593000000_42") is None  # read and handled again, as a malformed row is
    assert q.get("zalo", "g1/1765593060000_43").outcome == Outcome("not_an_order", "model: receipt")
    assert "legacy_row_skipped reason=malformed_audit_row" in caplog.text
    q.shutdown()

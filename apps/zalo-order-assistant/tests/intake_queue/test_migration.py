"""The migration of a version 2 queue file to version 3 (ADR-0021 "Data migration"). The file is built from the version
1 and 2 schema, as the Assistant before ADR-0021 left it."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

import pytest

from tests.intake_queue.test_queue_contract import DAY, Clock
from zalo_order_assistant.contracts.outcome import from_event
from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.events import VN_TZ
from zalo_order_assistant.intake_queue import CloudEvent, open_queue
from zalo_order_assistant.intake_queue._schema import _V1, _V2

NOW = 2_000_000.0
T = datetime(2026, 12, 13, 9, 0, tzinfo=VN_TZ).isoformat()


def v2_file(path):
    db = sqlite3.connect(path)
    db.executescript(_V1 + _V2 + "PRAGMA user_version = 2;")
    cols = (
        "channel, id, source, type, time, traceparent, data, state, attempts, not_before, line, status, reason,"
        " order_id, result, put_at, settled_at, closed_at"
    )

    def add(
        channel, id, state, *, data=None, line=None, status=None, reason=None, order_id=None, result=None, at=NOW - 100
    ):
        done = state in ("settled", "closed")
        trace = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
        dump = lambda v: json.dumps(v) if v is not None else None  # noqa: E731
        db.execute(
            f"INSERT INTO events ({cols}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (channel, id, f"/channels/{channel}/g1", f"intake.{channel}.x.v1", T, trace)
            + (dump(data), state, 1 if state == "processing" else 0, 0, dump(line), status, reason, order_id)
            + (dump(result), at, at if done else None, at if state == "closed" else None),
        )

    add("zalo", "z-queued", "queued", data={"text": "secret q"})
    add("zalo", "z-processing", "processing", data={"text": "secret p"}, line={"op": "add"})
    add("zalo", "z-settled", "settled", data={"text": "secret s"}, status="not_an_order", reason="chat")
    add("zalo", "z-closed", "closed", status="done", order_id="o1")
    add("zalo", "z-closed-skipped", "closed", status="skipped", reason="own message")
    add("zalo", "z-old", "closed", status="not_an_order", reason="chat", at=NOW - 30 * DAY)
    add("voice", "v-queued", "queued", data={"transcript": "secret t"})
    add("voice", "v-settled", "settled", data={"transcript": "secret t"}, status="failed", reason="not_understood",
        result={"error": "not_understood", "detail": "Anh Nam"})  # fmt: skip
    add("voice", "v-closed", "closed", status="done", order_id="o2")
    db.commit()
    db.close()


@pytest.fixture
def migrated(tmp_path):
    path = tmp_path / "q.db"
    v2_file(path)
    q = open_queue(path, clock=Clock_at(NOW))
    yield q, sqlite3.connect(path)
    q.shutdown()


def Clock_at(t):
    c = Clock()
    c.t = t
    return c


def test_given_a_version_2_file_when_opened_then_it_is_at_version_3_and_the_old_table_is_gone(migrated):
    _, db = migrated
    assert db.execute("PRAGMA user_version").fetchone()[0] == 3
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "events" not in tables and "events_v2" not in tables and {"event", "journal"} <= tables


def test_given_open_inputs_then_they_stay_open_in_their_inbox_with_their_data_and_line(migrated):
    """Risk: an input waiting at the upgrade is lost, or its sent line is asked of the model again (1.1, 1.5)."""
    q, _ = migrated
    assert q.depth("inbox.zalo") == 2 and q.depth("inbox.voice") == 1
    assert q.recover() == 1  # the one that was being tried is back, cut off, with one more attempt
    first = q.dequeue(["inbox.zalo"])
    assert first.event.id == "z-queued" and first.event.data == {"text": "secret q"} and first.checkpoint is None
    q.ack(first)
    d = q.dequeue(["inbox.zalo"])
    assert d.event.id == "z-processing" and d.checkpoint == {"op": "add"} and d.attempts == 2 and d.cut_off


def test_given_finished_inputs_within_the_retention_then_their_keys_are_kept_and_their_text_is_gone(migrated):
    """Risk: after the upgrade a re-read message is handled again (1.2), or text outlives its handling."""
    q, db = migrated
    for id_ in ("z-settled", "z-closed", "z-closed-skipped"):
        assert q.enqueue("inbox.zalo", CloudEvent(id=id_, source="/channels/zalo/g1", type="t")) is False
    assert q.enqueue("inbox.voice", CloudEvent(id="v-closed", source="/channels/voice/g1", type="t")) is False
    assert db.execute("SELECT COUNT(*) FROM event WHERE state = 'done' AND data IS NOT NULL").fetchone()[0] == 0


def test_given_a_finished_input_older_than_the_retention_then_its_key_is_dropped_but_its_outcome_stays(migrated):
    q, db = migrated
    assert q.enqueue("inbox.zalo", CloudEvent(id="z-old", source="/channels/zalo/g1", type="t")) is True
    assert db.execute("SELECT status, reason FROM journal WHERE key = 'z-old'").fetchone() == ("not_an_order", "chat")


def test_given_every_outcome_then_the_journal_has_a_row_without_the_answer(migrated):
    """Risk: the audit view loses a message that made no order (2.4)."""
    _, db = migrated
    rows = db.execute("SELECT channel, key, status, reason, order_id FROM journal ORDER BY key").fetchall()
    assert [r[1] for r in rows] == ["v-closed", "v-settled", "z-closed", "z-closed-skipped", "z-old", "z-settled"]
    assert ("voice", "v-settled", "failed", "not_understood", None) in rows
    assert not any("Anh Nam" in str(r) for r in db.execute("SELECT * FROM journal"))


def test_given_the_audit_view_then_it_keeps_its_columns_and_lists_what_is_not_done(migrated):
    """Risk: the operator's query breaks (manual section 6)."""
    _, db = migrated
    cur = db.execute("SELECT channel, key, sent_at, reason, status, recorded_at FROM audit ORDER BY key")
    rows = cur.fetchall()
    assert [r[1] for r in rows] == ["v-settled", "z-closed-skipped", "z-old", "z-settled"]
    assert rows[0][2] == T and rows[0][4] == "failed"


def test_given_a_voice_outcome_the_board_has_not_got_then_it_waits_in_the_reply_queue_with_its_answer(migrated):
    """Risk: a command's answer is lost at the upgrade, and the chef's board stays on "working" (3.6)."""
    q, _ = migrated
    assert q.depth("replies.voice") == 1
    d = q.dequeue(["replies.voice"])
    reported = from_event(d.event)
    assert reported.key == "v-settled" and reported.channel == "voice"
    assert reported.outcome.status is OutcomeStatus.FAILED
    assert reported.outcome.result == {"error": "not_understood", "detail": "Anh Nam"}
    assert d.event.source == "/assistant"


def test_given_a_migrated_file_when_opened_again_then_nothing_changes(tmp_path):
    path = tmp_path / "q.db"
    v2_file(path)
    open_queue(path, clock=Clock_at(NOW)).shutdown()
    q = open_queue(path, clock=Clock_at(NOW))
    assert q.depth("inbox.zalo") == 2 and q.depth("replies.voice") == 1
    q.shutdown()


def test_given_a_migration_that_fails_then_the_file_stays_at_version_2(tmp_path):
    """Risk: a half-migrated file that no version can open."""
    path = tmp_path / "q.db"
    v2_file(path)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE journal (x)")  # in the way of version 3
    db.commit()
    db.close()
    with pytest.raises(sqlite3.OperationalError):
        open_queue(path, clock=Clock_at(NOW))
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 9

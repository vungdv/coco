"""The journal's own SQLite file (ADR-0026): it has its schema, and keeps the rows of an older file."""

from __future__ import annotations

import os
import sqlite3
import stat
from datetime import datetime

from assistant.contracts.outcome import Outcome, Reported
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.events import VN_TZ
from assistant.journal import SqliteJournalStore

SENT = datetime(2026, 12, 13, 9, 30, tzinfo=VN_TZ)


def reported(key: str, status: OutcomeStatus = OutcomeStatus.NOT_AN_ORDER, reason: str = "receipt") -> Reported:
    return Reported("zalo", key, SENT, Outcome(status, reason))


def test_given_no_file_when_the_store_opens_then_it_creates_the_journal_and_the_audit_view_private_to_its_owner(
    tmp_path,
):
    """Risk: the journal has no table to write to now that the queue's migration no longer makes it, and the audit view
    the operator queries is missing; or outcomes are readable by other users of the machine (Q-SEC)."""
    path = tmp_path / "data" / "intake.db"
    store = SqliteJournalStore(path)
    assert store.add(reported("g1/1"), 100.0) and store.add(reported("g1/2", OutcomeStatus.DONE, ""), 101.0)
    store.close()
    db = sqlite3.connect(path)
    assert db.execute("SELECT key, status FROM audit").fetchall() == [("g1/1", "not_an_order")]  # not `done`
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_given_an_outcome_already_journaled_then_it_is_not_written_twice(tmp_path):
    """Risk: a crash between the write and the ack makes the audit log list a message twice."""
    store = SqliteJournalStore(tmp_path / "j.db")
    assert store.add(reported("g1/1"), 1.0) is True
    assert store.add(reported("g1/1", OutcomeStatus.FAILED, "x"), 2.0) is False
    store.close()
    assert sqlite3.connect(tmp_path / "j.db").execute("SELECT status FROM journal").fetchall() == [("not_an_order",)]


def test_given_a_file_the_sqlite_queue_made_when_the_store_opens_then_its_rows_are_kept(tmp_path):
    """Risk: a shop's audit log is lost the day the SQLite queue goes: its file already holds the journal."""
    path = tmp_path / "intake.db"
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE journal (seq INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, key TEXT NOT NULL,
          sent_at TEXT, status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', order_id TEXT,
          recorded_at REAL NOT NULL, UNIQUE (channel, key));
        CREATE TABLE event (seq INTEGER PRIMARY KEY, queue TEXT);
        INSERT INTO journal (channel, key, status, reason, recorded_at) VALUES ('zalo', 'g1/old', 'failed', 'x', 5.0);
        PRAGMA user_version = 6;
        """
    )
    db.commit()
    db.close()
    store = SqliteJournalStore(path)
    assert store.add(reported("g1/new"), 6.0) and not store.add(reported("g1/old"), 7.0)
    store.close()
    keys = [r[0] for r in sqlite3.connect(path).execute("SELECT key FROM audit ORDER BY key")]
    assert keys == ["g1/new", "g1/old"]

"""The move of the old acked and audit stores into the journal (ADR-0019)."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from assistant.contracts.outcome import Outcome
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.events import VN_TZ
from assistant.journal import MemoryJournalStore, SqliteJournalStore
from assistant.journal.legacy import import_legacy_stores

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=VN_TZ).timestamp()
SENT = datetime(2026, 12, 13, 9, 30, tzinfo=VN_TZ)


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

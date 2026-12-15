"""Where the journal's rows live: the `journal` table of the queue's SQLite file (created by the queue's migration, so
the file has one schema), and a list for tests."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from zalo_order_assistant.contracts.outcome import Reported


class SqliteJournalStore:
    """Its own connection to the queue's file, which the queue has already migrated."""

    def __init__(self, path: str | Path) -> None:
        self._db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=30)
        self._db.execute("PRAGMA synchronous = FULL")
        self._lock = threading.Lock()

    def add(self, reported: Reported, recorded_at: float) -> bool:
        o = reported.outcome
        with self._lock:
            cursor = self._db.execute(
                "INSERT OR IGNORE INTO journal (channel, key, sent_at, status, reason, order_id, recorded_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    reported.channel,
                    reported.key,
                    reported.sent_at.isoformat() if reported.sent_at else None,
                    o.status.value,
                    o.reason,
                    o.order_id,
                    recorded_at,
                ),
            )
        return cursor.rowcount == 1

    def close(self) -> None:
        with self._lock:
            self._db.close()


class MemoryJournalStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], tuple[Reported, float]] = {}

    def add(self, reported: Reported, recorded_at: float) -> bool:
        key = (reported.channel, reported.key)
        if key in self.rows:
            return False
        self.rows[key] = (reported, recorded_at)
        return True

"""Where the journal's rows live: the `journal` table of a local SQLite file, with the `audit` view over it (the
operator's query), and a dict for tests. The store creates both when they are not there. A file the SQLite queue made
before ADR-0026 already has them, and keeps its rows."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from assistant.contracts.outcome import Reported

_SCHEMA = """
CREATE TABLE IF NOT EXISTS journal (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  channel TEXT NOT NULL,
  key TEXT NOT NULL,
  sent_at TEXT,
  status TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  order_id TEXT,
  recorded_at REAL NOT NULL,
  UNIQUE (channel, key)
);
CREATE VIEW IF NOT EXISTS audit AS
  SELECT channel, key, sent_at, reason, status,
         strftime('%Y-%m-%dT%H:%M:%S+00:00', recorded_at, 'unixepoch') AS recorded_at
  FROM journal WHERE status <> 'done';
"""


class SqliteJournalStore:
    """A local SQLite file, private to its owner: the journal keeps no message text, but it names every outcome."""

    def __init__(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.touch(mode=0o600)
        path.chmod(0o600)
        self._db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=30)
        self._db.execute("PRAGMA synchronous = FULL")
        self._db.executescript(_SCHEMA)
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

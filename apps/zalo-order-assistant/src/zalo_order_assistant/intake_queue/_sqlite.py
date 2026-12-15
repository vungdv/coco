"""The intake queue in one SQLite file next to the Assistant's other local stores (ADR-0019, order-intake 2.design.md).

Durable: autocommit with `synchronous=FULL`, and each state change is one transaction. The file holds message text
until its event closes, so it is created readable by its owner only (like the Chrome profile), and `secure_delete`
overwrites erased text. One connection, guarded by a lock: the reader thread puts, the Order Assistant thread does the
rest. Outcome handlers run after the lock is released, so a handler may call `close`.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from zalo_order_assistant.intake_queue._envelope import IntakeEvent
from zalo_order_assistant.intake_queue._port import (
    DEAD_LETTER,
    INTERRUPTED,
    ChannelStats,
    Closed,
    Head,
    Outcome,
    OutcomeHandler,
    OutcomeStatus,
    Record,
    Recovery,
    State,
    StateError,
    choose_head,
)

_V1 = """
CREATE TABLE events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  channel TEXT NOT NULL,
  id TEXT NOT NULL,
  source TEXT NOT NULL,
  type TEXT NOT NULL,
  time TEXT,
  subject TEXT,
  traceparent TEXT,
  data TEXT,
  state TEXT NOT NULL CHECK (state IN ('queued', 'processing', 'settled', 'closed')),
  attempts INTEGER NOT NULL DEFAULT 0,
  not_before REAL NOT NULL DEFAULT 0,
  line TEXT,
  sent INTEGER NOT NULL DEFAULT 0,
  status TEXT,
  reason TEXT,
  order_id TEXT,
  put_at REAL NOT NULL,
  settled_at REAL,
  closed_at REAL,
  UNIQUE (channel, id)
);
CREATE INDEX events_state ON events (state, channel, seq);
CREATE VIEW audit AS
  SELECT channel, id AS key, time AS sent_at, reason, status,
         strftime('%Y-%m-%dT%H:%M:%S+00:00', settled_at, 'unixepoch') AS recorded_at
  FROM events WHERE status IS NOT NULL AND status <> 'done';
"""

# Slice 2: the outcome's answer for the source (voice: the PATCH `result`), as JSON; erased on close.
_V2 = """
ALTER TABLE events ADD COLUMN result TEXT;
"""

# Forward-only migrations: entry i takes the file from `user_version` i to i + 1. A shipped entry is never edited;
# a schema change appends one (AGENTS.md, Principle 1.4).
MIGRATIONS: tuple[str, ...] = (_V1, _V2)
SCHEMA_VERSION = len(MIGRATIONS)


class SchemaVersionError(RuntimeError):
    """The queue file was written by a newer version of the Assistant than this one."""


_COLUMNS = (
    "seq, channel, id, source, type, time, subject, traceparent, data, state, attempts, line, sent, status, "
    "reason, order_id, result"
)


def _create_private(path: Path) -> None:
    """Create the file readable and writable by its owner only, or tighten an existing one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    os.chmod(path, 0o600)


class SqliteIntakeQueue:
    def __init__(self, path: str | Path, *, max_attempts: int = 5, clock: Callable[[], float] = time.time) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.max_attempts = max_attempts
        self._clock = clock
        if str(path) != ":memory:":
            _create_private(Path(path))
        self._db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self._db.execute("PRAGMA synchronous = FULL")
        self._db.execute("PRAGMA secure_delete = ON")
        try:
            self._migrate(str(path))
        except BaseException:
            self._db.close()
            raise
        self._lock = threading.Lock()
        self._handlers: dict[str, list[OutcomeHandler]] = {}

    def _migrate(self, where: str) -> None:
        """Bring the file to SCHEMA_VERSION, one transaction per migration; refuse a file from a newer version."""
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise SchemaVersionError(
                f"intake queue {where} has schema version {version}, newer than this Assistant's {SCHEMA_VERSION};"
                " run the newer Assistant or restore a backup"
            )
        for target in range(version + 1, SCHEMA_VERSION + 1):
            try:
                self._db.executescript(
                    f"BEGIN IMMEDIATE;\n{MIGRATIONS[target - 1]}\nPRAGMA user_version = {target};\nCOMMIT;"
                )
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    # --- helpers ----------------------------------------------------------------------------------------------------

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    @staticmethod
    def _record(row: tuple) -> Record:
        (
            _seq,
            _ch,
            id_,
            source,
            type_,
            time_,
            subject,
            traceparent,
            data,
            state,
            attempts,
            line,
            sent,
            status,
            reason,
            order_id,
            result,
        ) = row
        event = IntakeEvent(
            id=id_,
            source=source,
            type=type_,
            time=datetime.fromisoformat(time_) if time_ else None,
            subject=subject,
            traceparent=traceparent,
            data=json.loads(data) if data is not None else None,
        )
        answer = json.loads(result) if result is not None else None
        # The stored text is read back as an OutcomeStatus, so a status this Assistant does not know fails loudly.
        outcome = Outcome(OutcomeStatus(status), reason or "", order_id, answer) if status is not None else None
        return Record(
            event, State(state), attempts, json.loads(line) if line is not None else None, bool(sent), outcome
        )

    def _row(self, db: sqlite3.Connection, channel: str, id: str) -> tuple | None:
        return db.execute(f"SELECT {_COLUMNS} FROM events WHERE channel = ? AND id = ?", (channel, id)).fetchone()

    def _require(self, db: sqlite3.Connection, channel: str, id: str, *states: State) -> tuple:
        row = self._row(db, channel, id)
        if row is None:
            raise StateError(f"no event {channel}/{id}")
        if State(row[9]) not in states:
            raise StateError(f"event {channel}/{id} is {row[9]}, not {'/'.join(states)}")
        return row

    def _handoff(self, records: Iterable[Record]) -> None:
        for rec in records:
            for handler in self._handlers.get(rec.channel, []):
                handler(rec)

    # --- port -------------------------------------------------------------------------------------------------------

    def put(self, event: IntakeEvent) -> tuple[Record, bool]:
        with self._tx() as db:
            row = self._row(db, event.channel, event.id)
            if row is not None:
                return self._record(row), False
            db.execute(
                "INSERT INTO events (channel, id, source, type, time, subject, traceparent, data, state, put_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)",
                (
                    event.channel,
                    event.id,
                    event.source,
                    event.type,
                    event.time.isoformat() if event.time else None,
                    event.subject,
                    event.traceparent,
                    json.dumps(event.data, ensure_ascii=False) if event.data is not None else None,
                    self._clock(),
                ),
            )
            row = self._row(db, event.channel, event.id)
        assert row is not None
        return self._record(row), True

    def get(self, channel: str, id: str) -> Record | None:
        with self._lock:
            row = self._row(self._db, channel, id)
        return self._record(row) if row else None

    def take(self, *, skip: Collection[str] = ()) -> Record | None:
        with self._tx() as db:
            rows = db.execute(
                "SELECT e.channel, e.seq, e.state, e.not_before FROM events e"
                " JOIN (SELECT channel, MIN(seq) AS seq FROM events WHERE state IN ('queued', 'processing')"
                "       GROUP BY channel) h ON e.seq = h.seq"
            ).fetchall()
            head = choose_head([Head(c, s, State(st), nb) for c, s, st, nb in rows], self._clock(), skip)
            if head is None:
                return None
            db.execute("UPDATE events SET state = 'processing' WHERE seq = ?", (head.seq,))
            row = db.execute(f"SELECT {_COLUMNS} FROM events WHERE seq = ?", (head.seq,)).fetchone()
        return self._record(row)

    def mark_sent(self, channel: str, id: str, line: Any) -> None:
        with self._tx() as db:
            self._require(db, channel, id, State.PROCESSING)
            db.execute(
                "UPDATE events SET line = ?, sent = 1 WHERE channel = ? AND id = ?",
                (json.dumps(line, ensure_ascii=False), channel, id),
            )

    def release(self, channel: str, id: str, *, delay: float, count_attempt: bool, reason: str = "") -> Record:
        with self._tx() as db:
            row = self._require(db, channel, id, State.PROCESSING)
            attempts = row[10] + (1 if count_attempt else 0)
            if count_attempt and attempts >= self.max_attempts:
                db.execute(
                    "UPDATE events SET state = 'settled', attempts = ?, status = ?, reason = ?, settled_at = ?"
                    " WHERE channel = ? AND id = ?",
                    (attempts, DEAD_LETTER, reason, self._clock(), channel, id),
                )
            else:
                db.execute(
                    "UPDATE events SET state = 'queued', attempts = ?, not_before = ? WHERE channel = ? AND id = ?",
                    (attempts, self._clock() + max(delay, 0.0), channel, id),
                )
            rec = self._record(self._row(db, channel, id))  # type: ignore[arg-type]
        if rec.state is State.SETTLED:
            self._handoff([rec])
        return rec

    def settle(self, channel: str, id: str, outcome: Outcome) -> None:
        with self._tx() as db:
            self._require(db, channel, id, State.PROCESSING)
            db.execute(
                "UPDATE events SET state = 'settled', status = ?, reason = ?, order_id = ?, result = ?, settled_at = ?"
                " WHERE channel = ? AND id = ?",
                (
                    outcome.status,
                    outcome.reason,
                    outcome.order_id,
                    json.dumps(outcome.result, ensure_ascii=False) if outcome.result is not None else None,
                    self._clock(),
                    channel,
                    id,
                ),
            )
            rec = self._record(self._row(db, channel, id))  # type: ignore[arg-type]
        self._handoff([rec])

    def close(self, channel: str, id: str) -> None:
        with self._tx() as db:
            row = self._require(db, channel, id, State.SETTLED, State.CLOSED)
            if row[9] == State.CLOSED:
                return
            db.execute(
                "UPDATE events SET state = 'closed', data = NULL, line = NULL, result = NULL, closed_at = ?"
                " WHERE channel = ? AND id = ?",
                (self._clock(), channel, id),
            )

    def subscribe(self, channel: str, handler: OutcomeHandler) -> None:
        self._handlers.setdefault(channel, []).append(handler)

    def recover(self) -> Recovery:
        now = self._clock()
        with self._tx() as db:
            cut = db.execute("SELECT seq, attempts FROM events WHERE state = 'processing'").fetchall()
            requeued = dead = 0
            for seq, attempts in cut:
                if attempts + 1 >= self.max_attempts:
                    db.execute(
                        "UPDATE events SET state = 'settled', attempts = ?, status = ?, reason = ?, settled_at = ?"
                        " WHERE seq = ?",
                        (attempts + 1, DEAD_LETTER, INTERRUPTED, now, seq),
                    )
                    dead += 1
                else:
                    db.execute(
                        "UPDATE events SET state = 'queued', attempts = ?, not_before = 0 WHERE seq = ?",
                        (attempts + 1, seq),
                    )
                    requeued += 1
            unclosed = [
                self._record(r)
                for r in db.execute(f"SELECT {_COLUMNS} FROM events WHERE state = 'settled' ORDER BY seq").fetchall()
            ]
        self._handoff(unclosed)
        return Recovery(requeued, dead, len(unclosed))

    def import_closed(self, items: Iterable[Closed]) -> int:
        now = self._clock()
        rows = [
            (
                c.event.channel,
                c.event.id,
                c.event.source,
                c.event.type,
                c.event.time.isoformat() if c.event.time else None,
                c.event.subject,
                c.outcome.status,
                c.outcome.reason,
                c.outcome.order_id,
                now,
                c.settled_at.timestamp() if c.settled_at else None,
                now,
            )
            for c in items
        ]
        with self._tx() as db:
            before = db.total_changes
            db.executemany(
                "INSERT OR IGNORE INTO events (channel, id, source, type, time, subject, state, status, reason,"
                " order_id, put_at, settled_at, closed_at) VALUES (?, ?, ?, ?, ?, ?, 'closed', ?, ?, ?, ?, ?, ?)",
                rows,
            )
            return db.total_changes - before

    def stats(self) -> dict[str, ChannelStats]:
        now = self._clock()
        with self._lock:
            rows = self._db.execute(
                "SELECT channel,"
                " SUM(state = 'queued'), SUM(state = 'processing'),"
                " MIN(CASE WHEN state IN ('queued', 'processing') THEN put_at END),"
                " SUM(state = 'settled'), MIN(CASE WHEN state = 'settled' THEN settled_at END),"
                " SUM(status = ?), SUM(state = 'closed')"
                " FROM events GROUP BY channel",
                (DEAD_LETTER,),
            ).fetchall()
        return {
            ch: ChannelStats(
                queued=q or 0,
                processing=p or 0,
                oldest_open_age_seconds=now - oldest if oldest is not None else None,
                settled_unclosed=s or 0,
                oldest_unclosed_age_seconds=now - unclosed if unclosed is not None else None,
                dead_lettered=d or 0,
                closed=c or 0,
            )
            for ch, q, p, oldest, s, unclosed, d, c in rows
        }

    def shutdown(self) -> None:
        with self._lock:
            self._db.close()

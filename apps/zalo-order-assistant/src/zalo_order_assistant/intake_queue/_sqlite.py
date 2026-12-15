"""The event queue in one SQLite file next to the Assistant's other local stores (ADR-0021).

Durable: autocommit with `synchronous=FULL`, and each state change is one transaction. The file holds message text
until its event is acked, so it is created readable by its owner only (like the Chrome profile), and `secure_delete`
overwrites erased text. One connection, guarded by a lock: a producer thread enqueues, the consumers' threads do the
rest. A condition on the same lock wakes a blocked `dequeue` when anything changes, so no part wakes another.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from zalo_order_assistant.intake_queue._event import CloudEvent
from zalo_order_assistant.intake_queue._port import RETENTION_DAYS, Delivery, Head, StateError, pick
from zalo_order_assistant.intake_queue._schema import _V1, _V2, SCHEMA_VERSION, _v3

__all__ = ["SCHEMA_VERSION", "SchemaVersionError", "SqliteEventQueue"]

_COLUMNS = "seq, source, id, type, time, subject, traceparent, replyto, data, attempts, cut_off, receipt, checkpoint"


class SchemaVersionError(RuntimeError):
    """The queue file was written by a newer version of the Assistant than this one."""


def _create_private(path: Path) -> None:
    """Create the file readable and writable by its owner only, or tighten an existing one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    os.chmod(path, 0o600)


def _dump(value: Any) -> str | None:
    return json.dumps(value, ensure_ascii=False) if value is not None else None


def _load(text: str | None) -> Any:
    return json.loads(text) if text is not None else None


class SqliteEventQueue:
    def __init__(
        self,
        path: str | Path,
        *,
        retention_seconds: float = RETENTION_DAYS * 86400,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock, self._retention = clock, retention_seconds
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
        self._cond = threading.Condition()  # its re-entrant lock guards the connection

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
                if target == 3:
                    self._db.execute("BEGIN IMMEDIATE")
                    _v3(self._db, self._clock(), self._retention)
                    self._db.execute(f"PRAGMA user_version = {target}")
                    self._db.execute("COMMIT")
                else:
                    sql = (_V1, _V2)[target - 1]
                    self._db.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version = {target};\nCOMMIT;")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    # --- helpers ----------------------------------------------------------------------------------------------------

    @contextmanager
    def _tx(self, *, notify: bool = True) -> Iterator[sqlite3.Connection]:
        """One transaction. It wakes the blocked `dequeue`s, unless it changed nothing they wait for."""
        with self._cond:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")
            if notify:
                self._cond.notify_all()

    @staticmethod
    def _delivery(row: tuple, receipt: int) -> Delivery:
        (
            queue,
            _seq,
            source,
            id_,
            type_,
            time_,
            subject,
            traceparent,
            replyto,
            data,
            attempts,
            cut_off,
            _r,
            checkpoint,
        ) = row
        event = CloudEvent(
            id=id_,
            source=source,
            type=type_,
            time=datetime.fromisoformat(time_) if time_ else None,
            subject=subject,
            traceparent=traceparent,
            replyto=replyto,
            data=_load(data),
        )
        return Delivery(queue, event, attempts, bool(cut_off), _load(checkpoint), receipt)

    def _insert(self, db: sqlite3.Connection, queue: str, event: CloudEvent, **extra: Any) -> bool:
        state = "done" if "done_at" in extra else "ready"
        cursor = db.execute(
            "INSERT OR IGNORE INTO event (queue, source, id, type, time, subject, traceparent, replyto, data, state,"
            " enqueued_at, done_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                queue,
                event.source,
                event.id,
                event.type,
                event.time.isoformat() if event.time else None,
                event.subject,
                event.traceparent,
                event.replyto,
                None if state == "done" else _dump(event.data),
                state,
                self._clock(),
                extra.get("done_at"),
            ),
        )
        return cursor.rowcount == 1

    def _in_flight(self, db: sqlite3.Connection, d: Delivery) -> int:
        """The seq of the event this delivery holds, or StateError when it no longer holds it."""
        row = db.execute(
            "SELECT seq, state, receipt FROM event WHERE queue = ? AND source = ? AND id = ?",
            (d.queue, d.event.source, d.event.id),
        ).fetchone()
        if row is None or row[1] != "inflight" or row[2] != d.receipt:
            raise StateError(f"event {d.queue} {d.event.id} is not in flight under this delivery")
        return row[0]

    def _purge(self, db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM event WHERE state = 'done' AND done_at < ?", (self._clock() - self._retention,))

    # --- port -------------------------------------------------------------------------------------------------------

    def enqueue(self, queue: str, event: CloudEvent) -> bool:
        with self._tx() as db:
            return self._insert(db, queue, event)

    def dequeue(self, queues: Sequence[str], *, wait: float = 0) -> Delivery | None:
        deadline = time.monotonic() + wait
        with self._cond:
            while True:
                delivery, due_in = self._take(queues)
                remaining = deadline - time.monotonic()
                if delivery is not None or remaining <= 0:
                    return delivery
                self._cond.wait(remaining if due_in is None else min(remaining, due_in))

    def _take(self, queues: Sequence[str]) -> tuple[Delivery | None, float | None]:
        with self._tx(notify=False) as db:  # taking an event changes nothing another consumer waits for
            heads = []
            for queue in queues:
                row = db.execute(
                    "SELECT seq, state, not_before FROM event WHERE queue = ? AND state <> 'done' ORDER BY seq LIMIT 1",
                    (queue,),
                ).fetchone()
                heads.append(Head(row[0], row[1] == "ready", row[2]) if row else None)
            seq, due_in = pick(heads, self._clock())
            if seq is None:
                return None, due_in
            row = db.execute(f"SELECT queue, {_COLUMNS} FROM event WHERE seq = ?", (seq,)).fetchone()
            receipt = row[12] + 1
            db.execute("UPDATE event SET state = 'inflight', receipt = ?, cut_off = 0 WHERE seq = ?", (receipt, seq))
        return self._delivery(row, receipt), None

    def checkpoint(self, delivery: Delivery, state: Any) -> None:
        with self._tx() as db:
            db.execute("UPDATE event SET checkpoint = ? WHERE seq = ?", (_dump(state), self._in_flight(db, delivery)))

    def ack(self, delivery: Delivery, *, publish: Sequence[tuple[str, CloudEvent]] = ()) -> None:
        with self._tx() as db:
            seq = self._in_flight(db, delivery)
            db.execute(
                "UPDATE event SET state = 'done', data = NULL, checkpoint = NULL, done_at = ? WHERE seq = ?",
                (self._clock(), seq),
            )
            for queue, event in publish:
                self._insert(db, queue, event)
            self._purge(db)

    def nack(self, delivery: Delivery, *, delay: float = 0, count_attempt: bool = True) -> None:
        with self._tx() as db:
            seq = self._in_flight(db, delivery)
            db.execute(
                "UPDATE event SET state = 'ready', attempts = attempts + ?, not_before = ? WHERE seq = ?",
                (1 if count_attempt else 0, self._clock() + max(delay, 0.0), seq),
            )

    def depth(self, queue: str) -> int:
        with self._cond:
            return self._db.execute(
                "SELECT COUNT(*) FROM event WHERE queue = ? AND state <> 'done'", (queue,)
            ).fetchone()[0]

    def due_in(self, queue: str) -> float | None:
        """Seconds until the head of `queue` is due; None when it is empty or its head is in flight. Not part of the
        port: a test that drives the Assistant in one thread uses it to stand for the wait of `dequeue`."""
        with self._cond:
            row = self._db.execute(
                "SELECT state, not_before FROM event WHERE queue = ? AND state <> 'done' ORDER BY seq LIMIT 1", (queue,)
            ).fetchone()
        return None if row is None or row[0] != "ready" else max(row[1] - self._clock(), 0.0)

    def recover(self) -> int:
        with self._tx() as db:
            n = db.execute(
                "UPDATE event SET state = 'ready', attempts = attempts + 1, cut_off = 1, not_before = 0"
                " WHERE state = 'inflight'"
            ).rowcount
            self._purge(db)
            return n

    def import_done(self, items: Iterable[tuple[str, CloudEvent, float]]) -> int:
        cutoff = self._clock() - self._retention
        with self._tx() as db:
            return sum(self._insert(db, queue, event, done_at=at) for queue, event, at in items if at >= cutoff)

    def shutdown(self) -> None:
        with self._cond:
            self._db.close()

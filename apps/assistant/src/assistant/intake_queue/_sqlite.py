"""The event queue in one SQLite file next to the Assistant's other local stores (ADR-0021).

Durable: autocommit with `synchronous=FULL`, and each state change is one transaction. The file holds message text
until its event is acked, so it is created readable by its owner only (like the Chrome profile), and `secure_delete`
overwrites erased text. One connection, guarded by a lock: producer threads publish, the consumers' threads do the
rest. A condition on the same lock wakes a blocked `consume` when anything changes, so no part wakes another.

At start, an event left in flight by an unclean exit is ready again: delivery is at least once.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from assistant.intake_queue._event import CloudEvent
from assistant.intake_queue._port import Delivery, StateError
from assistant.intake_queue._schema import _V1, _V2, SCHEMA_VERSION, _v3, _v4, _v5, _v6

__all__ = ["SCHEMA_VERSION", "SchemaVersionError", "SqliteEventQueue"]

_COLUMNS = "seq, source, id, type, time, subject, traceparent, replyto, data, extensions"
_MIGRATION_RETENTION_SECONDS = 7 * 86400  # version 3 kept done events this long; version 4 drops them anyway


class SchemaVersionError(RuntimeError):
    """The queue file was written by a newer version of the Assistant than this one."""


def _create_private(path: Path) -> None:
    """Create the file readable and writable by its owner only, or tighten an existing one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    os.chmod(path, 0o600)


class SqliteEventQueue:
    def __init__(self, path: str | Path) -> None:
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
        self._cond = threading.Condition()  # its re-entrant lock guards the connection and `_out`
        self._out: dict[Delivery, int] = {}  # the deliveries in flight in this process, each with its event's seq
        self.recovered = self._db.execute("UPDATE event SET inflight = 0 WHERE inflight = 1").rowcount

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
                if target >= 3:
                    self._db.execute("BEGIN IMMEDIATE")
                    if target == 3:
                        _v3(self._db, time.time(), _MIGRATION_RETENTION_SECONDS)
                    elif target == 4:
                        _v4(self._db)
                    elif target == 5:
                        _v5(self._db)
                    else:
                        _v6(self._db)
                    self._db.execute(f"PRAGMA user_version = {target}")
                    self._db.execute("COMMIT")
                else:
                    sql = (_V1, _V2)[target - 1]
                    self._db.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version = {target};\nCOMMIT;")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    @contextmanager
    def _tx(self, *, notify: bool = True) -> Iterator[sqlite3.Connection]:
        """One transaction. It wakes the blocked `consume`s, unless it changed nothing they wait for."""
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

    def _delivery(self, queue: str, row: tuple) -> Delivery:
        seq, source, id_, type_, time_, subject, traceparent, replyto, data, extensions = row
        event = CloudEvent(
            id=id_,
            source=source,
            type=type_,
            time=datetime.fromisoformat(time_) if time_ else None,
            subject=subject,
            traceparent=traceparent,
            replyto=replyto,
            data=json.loads(data) if data is not None else None,
            extensions=json.loads(extensions) if extensions is not None else {},
        )
        delivery = Delivery(queue, event)
        self._out[delivery] = seq
        return delivery

    def _held(self, d: Delivery) -> int:
        """The seq of the event this delivery holds, or StateError when it no longer holds it."""
        if (seq := self._out.get(d)) is None:
            raise StateError(f"event {d.queue} {d.event.id} is not in flight under this delivery")
        return seq

    # --- port -------------------------------------------------------------------------------------------------------

    def publish(self, queue: str, event: CloudEvent) -> None:
        with self._tx() as db:
            db.execute(
                "INSERT INTO event (queue, source, id, type, time, subject, traceparent, replyto, data, extensions)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    queue,
                    event.source,
                    event.id,
                    event.type,
                    event.time.isoformat() if event.time else None,
                    event.subject,
                    event.traceparent,
                    event.replyto,
                    json.dumps(event.data, ensure_ascii=False) if event.data is not None else None,
                    json.dumps(event.extensions, ensure_ascii=False) if event.extensions else None,
                ),
            )

    def consume(self, queues: Sequence[str], *, wait: float = 0) -> Delivery | None:
        deadline = time.monotonic() + wait
        with self._cond:
            while True:
                if (delivery := self._take(queues)) is not None:
                    return delivery
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)

    def _take(self, queues: Sequence[str]) -> Delivery | None:
        with self._tx(notify=False) as db:  # taking an event changes nothing another consumer waits for
            for queue in queues:
                row = db.execute(
                    f"SELECT {_COLUMNS}, inflight FROM event WHERE queue = ? ORDER BY seq LIMIT 1", (queue,)
                ).fetchone()
                if row is None:
                    continue
                if row[-1]:
                    return None  # an earlier queue's event is being handled: later queues wait
                db.execute("UPDATE event SET inflight = 1 WHERE seq = ?", (row[0],))
                return self._delivery(queue, row[:-1])
        return None

    def ack(self, delivery: Delivery) -> None:
        with self._tx() as db:
            db.execute("DELETE FROM event WHERE seq = ?", (self._held(delivery),))
            del self._out[delivery]

    def nack(self, delivery: Delivery, *, requeue: bool = True) -> None:
        with self._tx() as db:
            seq = self._held(delivery)
            if requeue:
                db.execute("UPDATE event SET inflight = 0 WHERE seq = ?", (seq,))
            else:
                db.execute("DELETE FROM event WHERE seq = ?", (seq,))
            del self._out[delivery]

    def shutdown(self) -> None:
        with self._cond:
            self._db.close()

    # --- not part of the port: for the composition root (status, back-pressure) ----------------------------------

    def depth(self, queue: str) -> int:
        """Events of `queue` that are ready or in flight."""
        with self._cond:
            return self._db.execute("SELECT COUNT(*) FROM event WHERE queue = ?", (queue,)).fetchone()[0]

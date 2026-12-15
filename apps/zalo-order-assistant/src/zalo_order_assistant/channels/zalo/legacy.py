"""Move the stores of the Assistant before ADR-0019 into the queue and the journal: `acked.db` and `audit.db`.

Each acked key becomes a done `inbox.zalo` event, so a re-read message is a duplicate and writes nothing (order-intake
1.2), and a journal row. The queue refuses a key older than its retention period: the reader never goes back further
than that. The outcome is the key's latest audit row (status, reason, created time, recorded time) when it has one,
and `done` when it has none: then an order was saved, and the created time is read from the key. Audit rows whose key
was never acked are left out: that message is read and handled again, as before. So are keys that are not Zalo message
keys and keys whose latest audit row cannot be read (a time without its offset, or a status that is not an
`OutcomeStatus`, say): each is logged without the key. Such a message is handled again; if its line was already sent,
the Order API's idempotency key makes the second send a replay, not a second line.

Read only: the old files are not changed. Safe to run at every start; keys already in the queue and rows already in the
journal are skipped.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from zalo_order_assistant.contracts.outcome import Outcome, Reported
from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.contracts.queues import inbox
from zalo_order_assistant.contracts.zalo_message import CHANNEL, MESSAGE_V1, conversation_key, source_of
from zalo_order_assistant.events import VN_TZ
from zalo_order_assistant.intake_queue import CloudEvent, EventQueue
from zalo_order_assistant.journal import JournalStore

log = logging.getLogger(__name__)

_KEY_MS = re.compile(r"/(\d{13})_[^/]*$")  # the reader's message key: <conv>/<ms>_<uid> or <conv>/<ms>_h<hash>


@dataclass(frozen=True)
class Closed:
    """An event handled before the queue existed."""

    event: CloudEvent
    outcome: Outcome
    settled_at: datetime | None = None


def _time_from_key(key: str) -> datetime | None:
    m = _KEY_MS.search(key)
    return datetime.fromtimestamp(int(m.group(1)) / 1000, VN_TZ) if m else None


def _read(path: Path, sql: str) -> list[tuple]:
    # as_uri() percent-encodes the path, so a space, '#' or '?' in it cannot break the URI.
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return db.execute(sql).fetchall()
    except sqlite3.OperationalError:  # no such table: nothing to move
        return []
    finally:
        db.close()


def legacy_items(acked_path: Path, audit_path: Path) -> Iterator[Closed]:
    if not acked_path.exists():
        return
    audit: dict[str, tuple[str, str, str, str]] = {}
    if audit_path.exists():
        rows = _read(
            audit_path,
            "SELECT key, sent_at, reason, status, recorded_at FROM audit"
            " WHERE id IN (SELECT MAX(id) FROM audit GROUP BY key)",
        )
        audit = {key: (sent_at, reason, status, recorded_at) for key, sent_at, reason, status, recorded_at in rows}
    for (key,) in _read(acked_path, "SELECT key FROM acked"):
        try:
            source = source_of(conversation_key(key))
        except ValueError:
            log.warning("legacy_key_skipped reason=not_a_zalo_key")
            continue
        if key in audit:
            sent_at, reason, status, recorded_at = audit[key]
            try:
                event = CloudEvent(id=key, source=source, type=MESSAGE_V1, time=datetime.fromisoformat(sent_at))
                item = Closed(event, Outcome(OutcomeStatus(status), reason), datetime.fromisoformat(recorded_at))
            except (TypeError, ValueError):  # e.g. a time without its offset: skip the row, start anyway
                log.warning("legacy_row_skipped reason=malformed_audit_row")
                continue
            yield item
        else:
            yield Closed(
                CloudEvent(id=key, source=source, type=MESSAGE_V1, time=_time_from_key(key)),
                Outcome(OutcomeStatus.DONE),
            )


def import_legacy_stores(
    queue: EventQueue, journal: JournalStore, acked_path: Path, audit_path: Path, *, clock=time.time
) -> int:
    """Returns how many keys were new to the queue."""
    now = clock()
    items = list(legacy_items(acked_path, audit_path))
    done = [(inbox(CHANNEL), c.event, c.settled_at.timestamp() if c.settled_at else now) for c in items]
    n = queue.import_done(done)
    for c, (_, _, at) in zip(items, done, strict=True):
        journal.add(Reported(CHANNEL, c.event.id, c.event.time, c.outcome), at)
    if n:
        log.info("legacy_stores_imported events=%d", n)
    return n

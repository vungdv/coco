"""The event queue (ADR-0021): it keeps CloudEvents on disk and hands each to its consumer at least once, in order
within a named queue, and only once per key on the way in. It knows no channel, intent, order or outcome.
Spec: docs/specs/order-intake/.

Import from this package only; its other modules are private. The in-memory fake for tests is `intake_queue.testing`."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from zalo_order_assistant.intake_queue._event import CloudEvent
from zalo_order_assistant.intake_queue._port import RETENTION_DAYS, Delivery, EventQueue, StateError
from zalo_order_assistant.intake_queue._sqlite import SCHEMA_VERSION, SchemaVersionError, SqliteEventQueue


def open_queue(
    path: str | Path,
    *,
    retention_days: float = RETENTION_DAYS,
    clock: Callable[[], float] = time.time,
) -> EventQueue:
    """The queue kept in the SQLite file at `path`, created and migrated if need be. Done events are kept for
    `retention_days`, which must not be shorter than a channel may send the same event again."""
    return SqliteEventQueue(path, retention_seconds=retention_days * 86400, clock=clock)


__all__ = [
    "RETENTION_DAYS",
    "SCHEMA_VERSION",
    "CloudEvent",
    "Delivery",
    "EventQueue",
    "SchemaVersionError",
    "StateError",
    "open_queue",
]

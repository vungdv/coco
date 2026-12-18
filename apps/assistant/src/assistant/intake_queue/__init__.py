"""The event queue (ADR-0021): it keeps CloudEvents on disk and hands each to its consumer at least once, in order
within a named queue. It knows no channel, intent, order or outcome.
Spec: docs/specs/order-intake/.

Import from this package only; its other modules are private. The in-memory fake for tests is `intake_queue.testing`."""

from __future__ import annotations

from pathlib import Path

from assistant.intake_queue._event import CloudEvent
from assistant.intake_queue._port import EventQueue, QueueUnavailable, StateError
from assistant.intake_queue._sqlite import SCHEMA_VERSION, SchemaVersionError, SqliteEventQueue
from assistant.intake_queue._supabase import SupabaseEventQueue


def open_queue(path: str | Path) -> SqliteEventQueue:
    """The queue kept in the SQLite file at `path`, created and migrated if need be."""
    return SqliteEventQueue(path)


__all__ = [
    "SCHEMA_VERSION",
    "CloudEvent",
    "EventQueue",
    "SchemaVersionError",
    "QueueUnavailable",
    "SqliteEventQueue",
    "StateError",
    "SupabaseEventQueue",
    "open_queue",
]

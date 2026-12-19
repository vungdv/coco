"""The event queue (ADR-0021, ADR-0026): it keeps CloudEvents in Supabase and hands each to its consumer at least once,
in order within a named queue. It knows no channel, intent, order or outcome.
Spec: docs/specs/order-assistant/2.design-supabase-queue.md.

Import from this package only; its other modules are private. The in-memory fake for tests is `intake_queue.testing`."""

from __future__ import annotations

from assistant.intake_queue._event import CloudEvent
from assistant.intake_queue._port import DepthQueue, EventQueue, QueueUnavailable, QueueUnreachable, StateError
from assistant.intake_queue._supabase import SupabaseEventQueue

__all__ = [
    "CloudEvent",
    "DepthQueue",
    "EventQueue",
    "QueueUnavailable",
    "QueueUnreachable",
    "StateError",
    "SupabaseEventQueue",
]

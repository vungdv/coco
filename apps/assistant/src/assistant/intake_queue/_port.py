"""The event queue port (ADR-0021): the interface of any standard message queue or stream (Kafka, RabbitMQ, SQS, Azure
Service Bus, ...), so an adapter for one of them can replace the SQLite one.

A producer only `publish`es. A consumer `consume`s, then `ack`s or `nack`s each event it got. A queue hands each event
to its consumer at least once, in order within a named queue, and may hand the same event twice: a consumer that cares
deduplicates, the queue does not. It knows no channel, intent, order or outcome, and never reads `data`.

States of one event: ready -> inflight (consume) -> ready (nack with requeue) | gone (ack, or nack without requeue).
Both adapters, SQLite and the in-memory fake, pass one contract suite (tests/intake_queue/).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from assistant.intake_queue._event import CloudEvent


class StateError(RuntimeError):
    """An operation was asked of an event that is not the one in flight under that object (a bug in the caller)."""


class QueueUnavailable(RuntimeError):
    """The queue cannot be reached, or refuses our credentials: every call would fail alike (a systemic failure).
    Only an adapter whose store is remote raises it."""


class QueueUnreachable(QueueUnavailable):
    """The queue could not be reached or answered with a failure that may pass by itself (a dropped connection, a
    timeout, 408, 429, 5xx). A caller that can wait may try again; a bad key (401, 403, 404) stays a plain
    `QueueUnavailable`."""


class EventQueue(Protocol):
    """Broker-agnostic message queue interface."""

    def publish(self, queue: str, event: CloudEvent) -> None:
        """Store the event, ready, in `queue`."""
        ...

    def consume(self, queues: Sequence[str], *, wait: float = 0) -> CloudEvent | None:
        """The next event, or None. The event is handed out as one object that `ack` and `nack` need back: a later
        consume of the same event returns another object, so a late answer from an earlier holder is refused. How an
        adapter tells them apart is its own business (a Kafka offset, a delivery tag), so the event carries no token and
        does not say which queue it came from: a consumer routes on its `type`. `queues` are in priority order: while an
        earlier queue holds any event, also one in flight, later queues are not served. Within a queue the oldest event
        goes first, and a requeued one keeps its place. Waits up to `wait` seconds for an event."""
        ...

    def ack(self, event: CloudEvent) -> None:
        """Acknowledge successful processing: the event is gone."""
        ...

    def nack(self, event: CloudEvent, *, requeue: bool = True) -> None:
        """Reject the event: put it back in its place for redelivery, or with `requeue` False, drop it."""
        ...

    def shutdown(self) -> None:
        """Release the store. Nothing else may be called after it."""
        ...


class DepthQueue(EventQueue, Protocol):
    """An event queue that can also say how many events a queue holds, for the status line. Not part of the port."""

    def depth(self, queue: str) -> int:
        """Events of `queue` that are ready or in flight."""
        ...

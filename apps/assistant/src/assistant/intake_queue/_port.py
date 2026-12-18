"""The event queue port (ADR-0021): the interface of any standard message queue or stream (Kafka, RabbitMQ, SQS, Azure
Service Bus, ...), so an adapter for one of them can replace the SQLite one.

A producer only `publish`es. A consumer `consume`s, then `ack`s or `nack`s each delivery. A queue hands each event to
its consumer at least once, in order within a named queue, and may hand the same event twice: a consumer that cares
deduplicates, the queue does not. It knows no channel, intent, order or outcome, and never reads `data`.

States of one event: ready -> inflight (consume) -> ready (nack with requeue) | gone (ack, or nack without requeue).
Both adapters, SQLite and the in-memory fake, pass one contract suite (tests/intake_queue/).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from assistant.intake_queue._event import CloudEvent


class StateError(RuntimeError):
    """An operation was asked of an event that is not the one in flight under that delivery (a bug in the caller)."""


@dataclass(frozen=True, eq=False)
class Delivery:
    """One event handed to a consumer. `ack` and `nack` need this very object: a later delivery of the same event is
    another object, so a late answer from an earlier holder is refused. How an adapter tells them apart is its own
    business (a Kafka offset, a delivery tag), so a delivery compares by identity and carries no token."""

    queue: str
    event: CloudEvent


class EventQueue(Protocol):
    """Broker-agnostic message queue interface."""

    def publish(self, queue: str, event: CloudEvent) -> None:
        """Store the event, ready, in `queue`."""
        ...

    def consume(self, queues: Sequence[str], *, wait: float = 0) -> Delivery | None:
        """The next event, or None. `queues` are in priority order: while an earlier queue holds any event, also one
        in flight, later queues are not served. Within a queue the oldest event goes first, and a requeued one keeps
        its place. Waits up to `wait` seconds for an event."""
        ...

    def ack(self, delivery: Delivery) -> None:
        """Acknowledge successful processing: the event is gone."""
        ...

    def nack(self, delivery: Delivery, *, requeue: bool = True) -> None:
        """Reject the event: put it back in its place for redelivery, or with `requeue` False, drop it."""
        ...

    def shutdown(self) -> None:
        """Release the store. Nothing else may be called after it."""
        ...

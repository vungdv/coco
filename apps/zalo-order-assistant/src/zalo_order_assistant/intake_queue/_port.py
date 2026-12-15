"""The event queue port (ADR-0021): what a producer and a consumer may ask of the queue.

The queue keeps CloudEvents on disk and hands each to its consumer at least once, in order within a named queue, and
only once per key on the way in. It knows no channel, intent, order or outcome, and never reads `data` or a checkpoint.

States of one event: ready -> inflight (dequeue) -> ready (nack, or recover at start) | done (ack) -> deleted after
the retention period. Both adapters, SQLite and the in-memory fake, pass one contract suite (tests/intake_queue/).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from zalo_order_assistant.intake_queue._event import CloudEvent

RETENTION_DAYS = 7  # how long a done event's key is kept: later copies of it are refused meanwhile


class StateError(RuntimeError):
    """An operation was asked of an event that is not the one in flight under that delivery (a bug in the caller)."""


@dataclass(frozen=True)
class Delivery:
    """One event handed to a consumer. `ack`, `nack` and `checkpoint` need this very delivery: a later one of the same
    event has another receipt, so a late answer from an earlier holder is refused."""

    queue: str
    event: CloudEvent
    attempts: int = 0  # counted attempts before this delivery
    cut_off: bool = False  # the last delivery was cut off by an unclean exit
    checkpoint: Any = field(default=None, repr=False)  # the consumer's own note, as stored by `checkpoint`
    receipt: int = 0


class EventQueue(Protocol):
    def enqueue(self, queue: str, event: CloudEvent) -> bool:
        """Store the event, ready, in `queue`. Idempotent on (queue, source, id): False when the key is known,
        whether the event is waiting, in flight, or done and still retained. Nothing is stored then."""
        ...

    def dequeue(self, queues: Sequence[str], *, wait: float = 0) -> Delivery | None:
        """The next due event, or None. `queues` are in priority order: while an earlier queue holds any event, also
        one waiting for its retry, later queues are not served. Within a queue the oldest event goes first, and a
        `nack`ed one keeps its place. Waits up to `wait` seconds for an event to be due."""
        ...

    def checkpoint(self, delivery: Delivery, state: Any) -> None:
        """Store the consumer's note on the in-flight event; a later delivery carries it."""
        ...

    def ack(self, delivery: Delivery, *, publish: Sequence[tuple[str, CloudEvent]] = ()) -> None:
        """Mark the event done, erase its `data` and checkpoint, and enqueue the `publish` events, in one transaction
        (transactional outbox). A published key that is already known is skipped."""
        ...

    def nack(self, delivery: Delivery, *, delay: float = 0, count_attempt: bool = True) -> None:
        """Put the event back, due after `delay` seconds, in its place. With `count_attempt`, one attempt is counted."""
        ...

    def depth(self, queue: str) -> int:
        """Events of `queue` that are ready or in flight."""
        ...

    def recover(self) -> int:
        """Once, at start: put every in-flight event back, count one attempt and mark it cut off. Returns how many."""
        ...

    def import_done(self, items: Iterable[tuple[str, CloudEvent, float]]) -> int:
        """Once per start, for stores older than the queue: keep (queue, event, done time) as done events, so their
        keys are refused. Those older than the retention period are skipped. Returns how many were new."""
        ...

    def shutdown(self) -> None:
        """Release the store. Nothing else may be called after it."""
        ...


@dataclass(frozen=True)
class Head:
    """The oldest event of a queue that is not done."""

    seq: int
    ready: bool  # not in flight
    not_before: float


def pick(heads: Iterable[Head | None], now: float) -> tuple[int | None, float | None]:
    """The dequeue rule both adapters share. `heads` follow the queues' priority order, None for an empty queue.
    Returns the seq to deliver, or None and the seconds until the blocking head is due (None: not known)."""
    for head in heads:
        if head is None:
            continue
        if head.ready and head.not_before <= now:
            return head.seq, None
        return None, max(head.not_before - now, 0.0) if head.ready else None
    return None, None

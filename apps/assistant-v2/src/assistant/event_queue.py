"""What the worker needs from the event queue (ADR-0026): the port. The adapter that reaches the real queue is in
assistant.adapters.event_queue; tests may pass any other object with these methods."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from assistant.event import CloudEvent


@dataclass(frozen=True)
class Delivery:
    """An event taken from the queue, with the lease that `ack` gives back."""

    event: CloudEvent
    seq: int
    lease: str


class EventQueue(Protocol):
    """`consume` takes the oldest ready event under a lease, and `ack` removes it. An event that is never acked becomes
    ready again when its lease runs out, so a crash loses nothing."""

    def consume(self, queues: Sequence[str]) -> Delivery | None:
        """The oldest ready event of the first of `queues` that has one, or None when none has. While the head of a
        queue is leased, the queues after it are not served."""
        ...

    def ack(self, delivery: Delivery) -> None:
        """Remove the event. Raises when the lease is no longer held: the event was handed out again, or is gone."""
        ...

    def publish(self, queue: str, event: CloudEvent) -> None:
        """Store the event, ready, in the queue with this name. Raises when it is not stored."""
        ...

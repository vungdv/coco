"""The one interface the reader talks to: an event queue it publishes to. The reader reads nothing from it and knows
nothing of who reads the events."""

from __future__ import annotations

from typing import Any, Protocol


class QueueUnavailable(RuntimeError):
    """The queue cannot be reached, or refuses our key: every call would fail alike. Try again later."""


class PublishAborted(RuntimeError):
    """A stop ended the wait to publish again: the event was not published."""


class EventQueue(Protocol):
    def publish(self, queue: str, event: dict[str, Any]) -> None:
        """Put a CloudEvent in the named queue. Raises `QueueUnavailable` when the queue cannot take it now."""
        ...

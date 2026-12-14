"""The interfaces between the channels, the Order Assistant and the Order API client.

`main.py` is the only place that picks implementations.
"""

from __future__ import annotations

from typing import Protocol

from zalo_order_assistant.events import Event, Order, PublishResult


class Mediator(Protocol):
    def notify(self, event: Event) -> None:
        """Tell the consumer something happened. Safe from any thread."""
        ...


class MessageSource(Protocol):
    """An input source with its own thread: the Zalo reader, the voice poller. Each puts what it reads in the intake
    queue through its channel."""

    def start(self) -> None: ...
    def stop(self) -> None: ...


class LinePublisher(Protocol):  # the Order API client
    def publish_now(
        self, order: Order, traceparent: str | None = None, *, timeout: float | None = None
    ) -> PublishResult:
        """One `POST`. `timeout` caps it below the configured one."""
        ...

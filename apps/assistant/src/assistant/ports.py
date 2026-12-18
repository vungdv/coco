"""The interfaces between the voice channel, the Order Assistant and the Order API client.

`main.py` is the only place that picks implementations.
"""

from __future__ import annotations

from typing import Protocol

from assistant.events import Order, PublishResult


class LinePublisher(Protocol):  # the Order API client
    def publish_now(
        self, order: Order, traceparent: str | None = None, *, timeout: float | None = None
    ) -> PublishResult:
        """One `POST`. `timeout` caps it below the configured one."""
        ...

"""Publishing again when the queue is out of reach: exponential backoff with a cap, as a wrapper around any
`EventQueue`, so the reader does not know it is there.

A publish that fails because the queue is out of reach is tried again after the delay, until it works or `stop` is
called: the caller waits meanwhile, and nothing is skipped (order-intake 6.4). A failure that is not
`QueueUnavailable` is not tried again.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from zalo_reader.ports import EventQueue, PublishAborted, QueueUnavailable
from zalo_reader.trace_context import trace_id

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryPolicy:
    base_seconds: float = 2.0
    max_seconds: float = 60.0

    def delay(self, n: int) -> float:
        """The wait after the `n`th failure in a row (from 1): base, doubled each time, never above the cap."""
        return float(min(self.base_seconds * (2 ** (n - 1)), self.max_seconds))


class RetryingQueue:
    def __init__(
        self,
        queue: EventQueue,
        policy: RetryPolicy | None = None,
        *,
        wait: Callable[[float], bool] | None = None,
    ) -> None:
        """`wait`, for tests, replaces the wait between tries: it returns True when asked to stop."""
        self._queue = queue
        self._policy = policy or RetryPolicy()
        self._stopping = threading.Event()
        self._wait = wait or self._stopping.wait

    def stop(self) -> None:
        """End the wait of a publish that is being tried again. Call it before stopping the publisher's thread."""
        self._stopping.set()

    def publish(self, queue: str, event: dict[str, Any]) -> None:
        """Returns once the queue has the event. Raises `PublishAborted` when a stop came first."""
        tries = 0
        while True:
            try:
                self._queue.publish(queue, event)
                return
            except QueueUnavailable as e:
                tries += 1
                delay = self._policy.delay(tries)
                tid = trace_id(event.get("traceparent"))
                log.warning(
                    "queue_publish_failed queue=%s tries=%d retry_in=%.0fs reason=%s trace_id=%s",
                    queue,
                    tries,
                    delay,
                    e,
                    tid,
                )
                if self._wait(delay):
                    log.warning("queue_publish_dropped queue=%s trace_id=%s", queue, tid)
                    raise PublishAborted(queue) from e

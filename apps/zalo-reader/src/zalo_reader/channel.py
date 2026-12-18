"""The Zalo channel: carries what the reader reads into `inbox.zalo`, and its states into `reader.state`.

It only carries (ADR-0019 rule 1): it wraps each message and each state as a CloudEvent and publishes it. It never
reads the text. A message read again after a restart is published again: the queue does not drop a known key, and the
ledger's idempotency key makes the second line a replay (ADR-0021).

A publish that fails because the queue is out of reach is tried again after the retry delay, until it works or the
channel is stopped: the reader waits meanwhile, and nothing is skipped (order-intake 6.4). An event dropped by a stop
is read again at the next start, because the reader backfills.

To the reader it is the `Mediator`.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from zalo_reader.events import Event, ReaderState
from zalo_reader.queue import Publisher, QueueUnavailable
from zalo_reader.retry import RetryPolicy
from zalo_reader.trace_context import new_traceparent, trace_id
from zalo_reader.wire import INBOX, READER_STATE, message_event, state_event

log = logging.getLogger(__name__)


class ZaloChannel:
    def __init__(
        self,
        queue: Publisher,
        *,
        retry: RetryPolicy | None = None,
        wait: Callable[[float], bool] | None = None,
    ) -> None:
        """`wait`, for tests, replaces the wait between tries: it returns True when asked to stop."""
        self._queue = queue
        self._retry = retry or RetryPolicy()
        self._stopping = threading.Event()
        self._wait = wait or self._stopping.wait

    def stop(self) -> None:
        """End the wait of a publish that is being tried again. Call it before stopping the reader."""
        self._stopping.set()

    def notify(self, event: Event) -> None:
        """From the reader's thread: a message or a reader state is published."""
        traceparent = new_traceparent()
        if isinstance(event, ReaderState):
            if self._publish(READER_STATE, state_event(event, traceparent), traceparent):
                log.info(
                    "reader_state_put state=%s fatal=%s trace_id=%s",
                    event.state.value,
                    event.fatal,
                    trace_id(traceparent),
                )
            return
        if self._publish(INBOX, message_event(event.message, traceparent), traceparent):
            log.info("event_put id=%s trace_id=%s", event.message.key, trace_id(traceparent))

    def _publish(self, queue: str, event: dict[str, Any], traceparent: str) -> bool:
        """True when the queue has the event. False when a stop came first: nothing was published."""
        tries = 0
        while True:
            try:
                self._queue.publish(queue, event)
                return True
            except QueueUnavailable as e:
                tries += 1
                delay = self._retry.delay(tries)
                log.warning(
                    "queue_publish_failed queue=%s tries=%d retry_in=%.0fs reason=%s trace_id=%s",
                    queue,
                    tries,
                    delay,
                    e,
                    trace_id(traceparent),
                )
                if self._wait(delay):
                    log.warning("queue_publish_dropped queue=%s trace_id=%s", queue, trace_id(traceparent))
                    return False

"""The Zalo adapter: carries what the Zalo reader reads into `inbox.zalo`, and its states into `reader.state`.

ADR-0019 rule 1: it only carries. It wraps each message as an `intake.zalo.message.v1` CloudEvent and enqueues it, and
each reader state as an `intake.zalo.reader-state.v1` one. It never reads the text, and it publishes every message it
is given, those read again after a restart too: the queue does not drop a known key, so a message may be handled
twice, and the ledger's idempotency key makes the second line a replay (ADR-0021).
The Assistant never answers on Zalo (ADR-0011), so the event names no `replyto`: its outcome goes to the journal only.

A publish that fails because the queue is out of reach (a Supabase queue, ADR-0026) is tried again after the Assistant's
one retry delay, until it works or the channel is stopped: the reader waits meanwhile, and nothing is skipped. An event
dropped by a stop is read again at the next start (the reader backfills), and the ledger's key makes its line a replay.

To the reader it is the `Mediator`.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from assistant.contracts import reader_state
from assistant.contracts.queues import READER_STATE, inbox
from assistant.contracts.zalo_message import CHANNEL, to_event
from assistant.events import Event, ReaderState
from assistant.intake_queue import CloudEvent, EventQueue, QueueUnavailable
from assistant.shared.retry import RetryPolicy
from assistant.shared.trace_context import new_traceparent, trace_id

log = logging.getLogger(__name__)

INBOX = inbox(CHANNEL)


class ZaloChannel:
    def __init__(
        self,
        queue: EventQueue,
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
        """From the reader's thread: a message or a reader state is enqueued."""
        traceparent = new_traceparent()
        if isinstance(event, ReaderState):
            if self._publish(READER_STATE, reader_state.to_event(event, traceparent), traceparent):
                log.info(
                    "reader_state_put state=%s fatal=%s trace_id=%s",
                    event.state.value,
                    event.fatal,
                    trace_id(traceparent),
                )
            return
        if self._publish(INBOX, to_event(event.message, traceparent), traceparent):
            log.info("event_put channel=%s id=%s trace_id=%s", CHANNEL, event.message.key, trace_id(traceparent))

    def _publish(self, queue: str, event: CloudEvent, traceparent: str) -> bool:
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

"""The Zalo adapter: carries what the Zalo reader reads into `inbox.zalo`.

ADR-0019 rule 1: it only carries. It wraps each message as an `intake.zalo.message.v1` CloudEvent and enqueues it, and
passes reader states on. It never reads the text, and it publishes every message it is given, those read again after a
restart too: the queue does not drop a known key, so a message may be handled twice, and the ledger's idempotency key
makes the second line a replay (ADR-0021).
The Assistant never answers on Zalo (ADR-0011), so the event names no `replyto`: its outcome goes to the journal only.

To the reader it is the `Mediator`.
"""

from __future__ import annotations

import logging

from assistant.contracts.queues import inbox
from assistant.contracts.zalo_message import CHANNEL, to_event
from assistant.events import Event, MessageReceived
from assistant.intake_queue import EventQueue
from assistant.ports import Mediator
from assistant.shared.trace_context import new_traceparent, trace_id

log = logging.getLogger(__name__)

INBOX = inbox(CHANNEL)


class ZaloChannel:
    def __init__(self, queue: EventQueue, consumer: Mediator) -> None:
        self._queue = queue
        self._consumer = consumer

    def notify(self, event: Event) -> None:
        """From the reader's thread: a message is enqueued; anything else goes to the consumer."""
        if not isinstance(event, MessageReceived):
            self._consumer.notify(event)
            return
        traceparent = new_traceparent()
        self._queue.publish(INBOX, to_event(event.message, traceparent))
        log.info("event_put channel=%s id=%s trace_id=%s", CHANNEL, event.message.key, trace_id(traceparent))

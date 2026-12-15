"""The Zalo adapter: carries what the Zalo reader reads into `inbox.zalo`.

ADR-0019 rule 1: it only carries. It wraps each message as an `intake.zalo.message.v1` CloudEvent and enqueues it, and
passes reader states on. It never reads the text, and it enqueues every message it is given, those read again after a
restart too: the message key is the event's `id`, and the queue stores a known key once (ADR-0021; order-intake 1.2).
The Assistant never answers on Zalo (ADR-0011), so the event names no `replyto`: its outcome goes to the journal only.

To the reader it is the `Mediator`.
"""

from __future__ import annotations

import logging

from zalo_order_assistant.contracts.queues import inbox
from zalo_order_assistant.contracts.zalo_message import CHANNEL, to_event
from zalo_order_assistant.events import Event, MessageReceived
from zalo_order_assistant.intake_queue import EventQueue
from zalo_order_assistant.ports import Mediator
from zalo_order_assistant.shared.trace_context import new_traceparent, trace_id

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
        if self._queue.enqueue(INBOX, to_event(event.message, traceparent)):
            log.info("event_put channel=%s id=%s trace_id=%s", CHANNEL, event.message.key, trace_id(traceparent))

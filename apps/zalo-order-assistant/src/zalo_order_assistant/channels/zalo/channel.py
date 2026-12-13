"""The Zalo channel: carries what the Zalo reader reads into the intake queue, and closes each event once settled.

ADR-0019 rule 1: it only carries. It wraps each message as an `intake.zalo.message.v1` CloudEvent and puts it in the
queue, tells the consumer that something is waiting, and passes reader states on. It never reads the text. The
Assistant never answers on Zalo (ADR-0011), so the closed event is the record of the outcome: on settle, the
channel closes the event at once, which erases its text.

To the reader it is the `Mediator`; to the reader's adapter it is the store of keys already seen.
"""

from __future__ import annotations

import logging

from zalo_order_assistant.channels.zalo.event import CHANNEL, to_event
from zalo_order_assistant.events import Event, EventQueued, MessageReceived
from zalo_order_assistant.intake_queue.port import IntakeQueue, Record
from zalo_order_assistant.ports import Mediator
from zalo_order_assistant.shared.trace_context import new_traceparent, trace_id

log = logging.getLogger(__name__)


class ZaloChannel:
    def __init__(self, queue: IntakeQueue, consumer: Mediator) -> None:
        self._queue = queue
        self._consumer = consumer
        queue.subscribe(CHANNEL, self._on_outcome)

    def notify(self, event: Event) -> None:
        """From the reader's thread: a message is put in the queue; anything else goes to the consumer."""
        if not isinstance(event, MessageReceived):
            self._consumer.notify(event)
            return
        rec, created = self._queue.put(to_event(event.message, new_traceparent()))
        if created:
            log.info("event_put channel=%s id=%s trace_id=%s", CHANNEL, rec.id, trace_id(rec.event.traceparent))
            self._consumer.notify(EventQueued())

    def contains(self, key: str) -> bool:
        """True when the queue already holds this message, in any state (order-intake 1.2)."""
        return self._queue.get(CHANNEL, key) is not None

    def _on_outcome(self, rec: Record) -> None:
        self._queue.close(CHANNEL, rec.id)

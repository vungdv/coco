"""The Zalo adapter: carries what the Zalo reader reads into `inbox.zalo`, and its states into `reader.state`.

ADR-0019 rule 1: it only carries. It wraps each message as an `intake.zalo.message.v1` CloudEvent and enqueues it, and
each reader state as an `intake.zalo.reader-state.v1` one. It never reads the text, and it publishes every message it
is given, those read again after a restart too: the queue does not drop a known key, so a message may be handled
twice, and the ledger's idempotency key makes the second line a replay (ADR-0021).
The Assistant never answers on Zalo (ADR-0011), so the event names no `replyto`: its outcome goes to the journal only.

To the reader it is the `Mediator`.
"""

from __future__ import annotations

import logging

from assistant.contracts import reader_state
from assistant.contracts.queues import READER_STATE, inbox
from assistant.contracts.zalo_message import CHANNEL, to_event
from assistant.events import Event, ReaderState
from assistant.intake_queue import EventQueue
from assistant.shared.trace_context import new_traceparent, trace_id

log = logging.getLogger(__name__)

INBOX = inbox(CHANNEL)


class ZaloChannel:
    def __init__(self, queue: EventQueue) -> None:
        self._queue = queue

    def notify(self, event: Event) -> None:
        """From the reader's thread: a message or a reader state is enqueued."""
        traceparent = new_traceparent()
        if isinstance(event, ReaderState):
            self._queue.publish(READER_STATE, reader_state.to_event(event, traceparent))
            log.info(
                "reader_state_put state=%s fatal=%s trace_id=%s", event.state.value, event.fatal, trace_id(traceparent)
            )
            return
        self._queue.publish(INBOX, to_event(event.message, traceparent))
        log.info("event_put channel=%s id=%s trace_id=%s", CHANNEL, event.message.key, trace_id(traceparent))

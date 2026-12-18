"""The Zalo reader's side of the contract, for tests: it builds the events `apps/zalo-reader` publishes (the schemas in
`apps/zalo-reader/contracts/` say what they hold) and puts them in a queue. The Assistant never builds them."""

from __future__ import annotations

import uuid
from datetime import datetime

from assistant.contracts.queues import READER_STATE, inbox
from assistant.contracts.reader_state import READER_STATE_V1, SOURCE
from assistant.contracts.zalo_message import CHANNEL, MESSAGE_V1, conversation_key, source_of
from assistant.events import VN_TZ, Event, Message, ReaderState
from assistant.intake_queue import CloudEvent, EventQueue
from assistant.shared.trace_context import new_traceparent


def message_event(m: Message, traceparent: str) -> CloudEvent:
    return CloudEvent(
        id=m.key,
        source=source_of(conversation_key(m.key)),
        type=MESSAGE_V1,
        time=m.sent_at,
        subject=f"zalo:{m.sender_id}" if m.sender_id else None,
        traceparent=traceparent,
        data={"text": m.text, "sender": m.sender, "is_self": m.is_self},
    )


def state_event(s: ReaderState, traceparent: str, at: datetime | None = None) -> CloudEvent:
    return CloudEvent(
        id=uuid.uuid4().hex,
        source=SOURCE,
        type=READER_STATE_V1,
        time=at or datetime.now(VN_TZ),
        traceparent=traceparent,
        data={"state": s.state.value, "fatal": s.fatal},
    )


class ZaloChannel:
    """Stands in for the reader app: publishes what it is told to, as the reader would."""

    def __init__(self, queue: EventQueue) -> None:
        self._queue = queue

    def notify(self, event: Event, at: datetime | None = None) -> None:
        tp = new_traceparent()
        if isinstance(event, ReaderState):
            self._queue.publish(READER_STATE, state_event(event, tp, at))
        else:
            self._queue.publish(inbox(CHANNEL), message_event(event.message, tp))

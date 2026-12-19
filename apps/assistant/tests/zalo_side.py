"""The Zalo reader's side of the contract, for tests: it builds the messages `apps/zalo-reader` publishes (the schema
in `apps/zalo-reader/contracts/` says what they hold) and puts them in a queue. The Assistant never builds them."""

from __future__ import annotations

from assistant.contracts.queues import inbox
from assistant.contracts.zalo_message import CHANNEL, MESSAGE_V1, conversation_key, source_of
from assistant.events import Message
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


class ZaloChannel:
    """Stands in for the reader app: publishes what it is told to, as the reader would."""

    def __init__(self, queue: EventQueue) -> None:
        self._queue = queue

    def notify(self, message: Message) -> None:
        self._queue.publish(inbox(CHANNEL), message_event(message, new_traceparent()))

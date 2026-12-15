"""The Zalo message's event shape, `intake.zalo.message.v1`: a Zalo `Message` as a CloudEvent and back.

The contract between the Zalo channel and the `zalo` intent. Data only, no I/O. The Zalo channel wraps with
`to_event`; the consumer (the Order Assistant's zalo intent) unwraps with `to_message`. Attributes (order-intake
2.design.md "Envelope"):

- `id`: the Zalo message key, `<conversation key>/<message key>`; with the channel, the duplicate key
- `source`: `/channels/zalo/<conversation key>`, percent-encoded as one URI path segment; never the group's title
- `time`: when the customer sent the message (order-intake 2.1's created time)
- `subject`: `zalo:<sender id>`, the customer the line is for; absent for own messages and unknown senders
- `traceparent`: a new trace, started when the message is read
- `data`: `{"text", "sender", "is_self"}`
"""

from __future__ import annotations

from urllib.parse import quote

from zalo_order_assistant.events import Message
from zalo_order_assistant.intake_queue import IntakeEvent

CHANNEL = "zalo"
MESSAGE_V1 = "intake.zalo.message.v1"
_SUBJECT = "zalo:"


def conversation_key(message_key: str) -> str:
    """Zalo Web's key for the group: the prefix of the message key (the reader builds `<conv>/<message>`)."""
    conv, sep, rest = message_key.rpartition("/")
    if not sep or not conv or not rest:
        raise ValueError("a Zalo message key is <conversation key>/<message key>")
    return conv


def source_of(conv_key: str) -> str:
    return f"/channels/{CHANNEL}/{quote(conv_key, safe='')}"


def to_event(m: Message, traceparent: str) -> IntakeEvent:
    return IntakeEvent(
        id=m.key,
        source=source_of(conversation_key(m.key)),
        type=MESSAGE_V1,
        time=m.sent_at,
        subject=f"{_SUBJECT}{m.sender_id}" if m.sender_id else None,
        traceparent=traceparent,
        data={"text": m.text, "sender": m.sender, "is_self": m.is_self},
    )


def to_message(e: IntakeEvent) -> Message:
    """Raises ValueError when the event is not a well-formed Zalo message."""
    d = e.data
    if e.type != MESSAGE_V1 or e.time is None or not isinstance(d, dict) or not isinstance(d.get("text"), str):
        raise ValueError("not an intake.zalo.message.v1 event")
    subject = e.subject or ""
    return Message(
        key=e.id,
        chat="",  # the group's title is not carried (least data)
        sender=str(d.get("sender") or ""),
        is_self=bool(d.get("is_self")),
        text=d["text"],
        sent_at=e.time,
        sender_id=subject[len(_SUBJECT) :] if subject.startswith(_SUBJECT) else "",
    )

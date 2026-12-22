"""The event the reader publishes, as a CloudEvents 1.0 object (structured JSON mode). The published contract is
the JSON Schema file in `contracts/` (ADR-0027); the tests check every event built here against it.

- `intake.zalo.message.v1`, to `inbox.zalo`: `id` is `<conversation key>/<message key>`; `source` is
  `/channels/zalo/<conversation key>`, percent-encoded as one path segment (never the group's title); `time` is when the
  customer sent it; `subject` is `zalo:<sender id>`, absent for own messages and unknown senders. `data.chat` says
  whether the chat is a group or a private chat, and holds its title when Zalo Web shows one; the title stays in
  `data`, never in an attribute.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from zalo_reader.events import Message

INBOX = "inbox.zalo"
MESSAGE_V1 = "intake.zalo.message.v1"


def conversation_key(message_key: str) -> str:
    """Zalo Web's key for the group: the prefix of the message key (`<conversation key>/<message key>`)."""
    conv, sep, rest = message_key.rpartition("/")
    if not sep or not conv or not rest or conv.startswith("/"):
        raise ValueError("a Zalo message key is <conversation key>/<message key>")
    return conv


def check_message(m: Message) -> None:
    """Raises `ValueError` when `m` cannot be a valid `intake.zalo.message.v1` event; the reason never holds the
    text."""
    conversation_key(m.key)
    if m.sent_at.utcoffset() is None:
        raise ValueError("the time a message was sent has no UTC offset")


def chat_of(m: Message) -> dict[str, str]:
    chat = {"kind": "group" if m.is_group else "private"}
    if m.chat:
        chat["name"] = m.chat
    return chat


def message_event(m: Message, traceparent: str) -> dict[str, Any]:
    check_message(m)
    event: dict[str, Any] = {
        "specversion": "1.0",
        "id": m.key,
        "source": f"/channels/zalo/{quote(conversation_key(m.key), safe='')}",
        "type": MESSAGE_V1,
        "datacontenttype": "application/json",
        "time": m.sent_at.isoformat(),
        "traceparent": traceparent,
        "data": {"text": m.text, "sender": m.sender, "is_self": m.is_self, "chat": chat_of(m)},
    }
    if m.sender_id:
        event["subject"] = f"zalo:{m.sender_id}"
    return event

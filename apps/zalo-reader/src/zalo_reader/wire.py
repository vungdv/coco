"""The two events the reader publishes, as CloudEvents 1.0 objects (structured JSON mode). The published contract is
the JSON Schema files in `contracts/` (ADR-0027); the tests check every event built here against them.

- `intake.zalo.message.v1`, to `inbox.zalo`: `id` is `<conversation key>/<message key>`; `source` is
  `/channels/zalo/<conversation key>`, percent-encoded as one path segment (never the group's title); `time` is when the
  customer sent it; `subject` is `zalo:<sender id>`, absent for own messages and unknown senders.
- `intake.zalo.reader-state.v1`, to `reader.state`: a new `id` for every state; `time` is when it was published.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any
from urllib.parse import quote

from zalo_reader.events import VN_TZ, Message, ReaderState

INBOX = "inbox.zalo"
READER_STATE = "reader.state"
MESSAGE_V1 = "intake.zalo.message.v1"
READER_STATE_V1 = "intake.zalo.reader-state.v1"
READER_SOURCE = "/channels/zalo/reader"


def conversation_key(message_key: str) -> str:
    """Zalo Web's key for the group: the prefix of the message key (`<conversation key>/<message key>`)."""
    conv, sep, rest = message_key.rpartition("/")
    if not sep or not conv or not rest:
        raise ValueError("a Zalo message key is <conversation key>/<message key>")
    return conv


def message_event(m: Message, traceparent: str) -> dict[str, Any]:
    event: dict[str, Any] = {
        "specversion": "1.0",
        "id": m.key,
        "source": f"/channels/zalo/{quote(conversation_key(m.key), safe='')}",
        "type": MESSAGE_V1,
        "datacontenttype": "application/json",
        "time": m.sent_at.isoformat(),
        "traceparent": traceparent,
        "data": {"text": m.text, "sender": m.sender, "is_self": m.is_self},
    }
    if m.sender_id:
        event["subject"] = f"zalo:{m.sender_id}"
    return event


def state_event(s: ReaderState, traceparent: str) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": uuid.uuid4().hex,
        "source": READER_SOURCE,
        "type": READER_STATE_V1,
        "datacontenttype": "application/json",
        "time": datetime.now(VN_TZ).isoformat(),
        "traceparent": traceparent,
        "data": {"state": s.state.value, "fatal": s.fatal},
    }

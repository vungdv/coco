"""An event of a command spoken on 2026-12-21 for that day, with the day's customers."""

from datetime import datetime
from typing import Any

from assistant.event import CloudEvent
from assistant.voice import COMMAND_V1

REPLIES = "replies.voice.u1"
DEADLINE = 1_000_105.0
ORDERS = [
    {"customer_id": "zalo:1", "customer_name": "Lê Hương", "quantity": 7, "delivered": False},
    {"customer_id": "zalo:2", "customer_name": "Hương Giang", "quantity": 2, "delivered": False},
    {"customer_id": "zalo:3", "customer_name": "Chị Mai", "quantity": 1, "delivered": True},
]


def spoken_command(words: str = "Lê Hương 4 suất", replyto: str | None = REPLIES, **data: Any) -> CloudEvent:
    said = {"transcript": words, "delivery_date": "2026-12-21", "deadline": DEADLINE, "orders": ORDERS}
    return CloudEvent(
        specversion="1.0",
        id="c1",
        source="/channels/voice",
        type=COMMAND_V1,
        time=datetime.fromisoformat("2026-12-21T09:30:00+07:00"),
        traceparent="00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01",
        replyto=replyto,
        data=said | data,
    )

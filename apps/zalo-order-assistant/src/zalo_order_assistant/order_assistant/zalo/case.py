"""One Zalo message on its way through the `zalo` intent. Data only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from zalo_order_assistant.events import Message


@dataclass
class ZaloCase:
    message: Message
    created: date | None = None  # the day the message was written, in Vietnam (set by the guards)
    day: date | None = None  # the delivery day the message names, if it names one (set by the guards)

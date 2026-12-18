"""One Zalo message on its way through the pre-order intent, and how `open()` builds it. No I/O."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from assistant.events import VN_TZ, Message

NO_DAY = date.min  # `created` when `sent_at` has no day in Vietnam: missing, no zone, or out of range


@dataclass
class PreorderCase:
    """Built once, by `PreorderIntent.open()` through `PreorderCase.of`. Later steps read it and change only `day`.

    - `created` is the day the message was written, in Vietnam. A `sent_at` that is missing, has no zone or is out
      of range has no such day, so `created` is then `NO_DAY`. `guard()` fails every case created before 2020
      (`extractor: invalid created date`), `NO_DAY` among them, so no later step reads it. `open()` does not raise
      for it: that would settle the event as `invalid event`, and an own message must still be skipped, which
      `get_request()` does before the guard.
    - `day` is the delivery day the message names, if it names one. `guard()` sets it: it is the only field a step
      sets.
    """

    message: Message
    created: date
    day: date | None = None

    @classmethod
    def of(cls, message: Message) -> PreorderCase:
        return cls(message, created_day(message.sent_at))


def created_day(sent_at: datetime | None) -> date:
    """The day `sent_at` falls on in Vietnam; `NO_DAY` when it has none."""
    if sent_at is None or sent_at.utcoffset() is None:  # no zone: naive, or a zone that gives no offset
        return NO_DAY
    try:
        return sent_at.astimezone(VN_TZ).date()
    except OverflowError:  # within a day of year 1 or 9999
        return NO_DAY

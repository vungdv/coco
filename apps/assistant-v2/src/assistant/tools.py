"""The tools the model can call. For now each one only prints what the model decided."""

import datetime as dt
from typing import Literal

Op = Literal["add", "reduce", "set", "cancel", "note"]
IgnoreReason = Literal["chat", "question", "receipt", "thanks", "past", "several", "other"]


def record_order(
    op: Op,
    qty: int | None = None,
    date: dt.date | None = None,
    note: str | None = None,
    multiple_orders: bool = False,
) -> None:
    """Record a pre-order, a change to one, or a wish about the meal (op "note")."""
    print(f"record_order: op={op} qty={qty} date={date} note={note!r} multiple_orders={multiple_orders}")


def ignore_message(reason: IgnoreReason) -> None:
    """Ignore a message that is not a pre-order."""
    print(f"ignore_message: reason={reason}")

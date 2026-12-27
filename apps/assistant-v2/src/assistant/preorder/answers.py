"""The forms the model can answer a customer's message in. Each function turns the model's answer into a decision. The
model is sent the names, parameters and docstrings of `record_order` and `ignore_message`, so changing them changes what
it is asked."""

import datetime as dt

from assistant.decision import IgnoreMessage, IgnoreReason, Op, RecordOrder


def record_order(
    op: Op,
    qty: int | None = None,
    date: dt.date | None = None,
    note: str | None = None,
    multiple_orders: bool = False,
) -> RecordOrder:
    """Record a pre-order, a change to one, or a wish about the meal (op "note")."""
    return RecordOrder(op=op, qty=qty, date=date, note=note, multiple_orders=multiple_orders)


def ignore_message(reason: IgnoreReason) -> IgnoreMessage:
    """Ignore a message that is not a pre-order."""
    return IgnoreMessage(reason=reason)

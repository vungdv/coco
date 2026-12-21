"""The forms the model can answer in. Each function turns the model's answer into a decision. The model is sent the
names, parameters and docstrings of `record_order` and `ignore_message`, so changing them changes what it is asked."""

import datetime as dt
from typing import Literal

from assistant.decision import (
    IgnoreMessage,
    IgnoreReason,
    KitchenCommand,
    NoCommandReason,
    NotACommand,
    Op,
    RecordOrder,
    VoiceOp,
)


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


def voice_answer(
    tool: Literal["kitchen_command", "not_a_command"],
    customer: str | None = None,
    op: VoiceOp | None = None,
    qty: int | None = None,
    reason: NoCommandReason | None = None,
) -> KitchenCommand | NotACommand:
    """The JSON object the voice prompt asks for: the chef's command on one customer's order, or why there is none."""
    if tool == "not_a_command":
        return NotACommand(reason=reason or "unclear")
    if not customer or op is None:
        raise ValueError("a kitchen_command needs a customer and an op")
    return KitchenCommand(customer=customer, op=op, qty=qty)

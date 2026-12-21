"""What the agent does with the model's answer. For now each function only prints what the model decided."""

import datetime as dt
from typing import Literal

Op = Literal["add", "reduce", "set", "cancel", "note"]
IgnoreReason = Literal["chat", "question", "receipt", "thanks", "past", "several", "other"]
VoiceOp = Literal["total", "add", "reduce", "cancel", "delete"]
NoCommandReason = Literal["unclear", "several"]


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


def voice_answer(
    tool: Literal["kitchen_command", "not_a_command"],
    customer: str | None = None,
    op: VoiceOp | None = None,
    qty: int | None = None,
    reason: NoCommandReason | None = None,
) -> None:
    """The JSON object the voice prompt asks for: the chef's command on one customer's order, or why there is none."""
    if tool == "not_a_command":
        print(f"not_a_command: reason={reason or 'unclear'}")
    elif not customer or op is None:
        raise ValueError("a kitchen_command needs a customer and an op")
    else:
        print(f"kitchen_command: customer={customer!r} op={op} qty={qty}")

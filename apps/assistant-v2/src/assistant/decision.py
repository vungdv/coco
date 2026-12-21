"""What the agent decided about one event. Whoever runs the agent reads the decision: today the command line, which
prints it, and later the evals (docs/architecture/agent-evals.md)."""

import datetime as dt
from dataclasses import dataclass
from typing import Literal

Op = Literal["add", "reduce", "set", "cancel", "note"]
IgnoreReason = Literal["chat", "question", "receipt", "thanks", "past", "several", "other"]
VoiceOp = Literal["total", "add", "reduce", "cancel", "delete"]
NoCommandReason = Literal["unclear", "several"]


@dataclass(frozen=True)
class RecordOrder:
    """A Zalo message is a pre-order, a change to one, or a wish about the meal (op "note")."""

    op: Op
    qty: int | None = None
    date: dt.date | None = None
    note: str | None = None
    multiple_orders: bool = False

    def __str__(self) -> str:
        return (
            f"record_order: op={self.op} qty={self.qty} date={self.date} note={self.note!r} "
            f"multiple_orders={self.multiple_orders}"
        )


@dataclass(frozen=True)
class IgnoreMessage:
    """A Zalo message is not a pre-order."""

    reason: IgnoreReason

    def __str__(self) -> str:
        return f"ignore_message: reason={self.reason}"


@dataclass(frozen=True)
class KitchenCommand:
    """The chef spoke a command on one customer's order."""

    customer: str
    op: VoiceOp
    qty: int | None = None

    def __str__(self) -> str:
        return f"kitchen_command: customer={self.customer!r} op={self.op} qty={self.qty}"


@dataclass(frozen=True)
class NotACommand:
    """What the chef spoke is not a command the kitchen can carry out."""

    reason: NoCommandReason

    def __str__(self) -> str:
        return f"not_a_command: reason={self.reason}"


Decision = RecordOrder | IgnoreMessage | KitchenCommand | NotACommand

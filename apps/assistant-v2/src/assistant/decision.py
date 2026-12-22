"""What the agent decided about one event. Whoever runs the agent reads the decision: today the command line, which
prints it, and later the evals (docs/architecture/agent-evals.md)."""

import datetime as dt
from dataclasses import dataclass
from typing import Literal

Op = Literal["add", "reduce", "set", "cancel", "note"]
IgnoreReason = Literal["chat", "question", "receipt", "thanks", "past", "several", "other"]
VoiceOp = Literal["total", "add", "reduce", "cancel", "delete"]
NoCommandReason = Literal["unclear", "several"]
BlockReason = Literal[
    "injection",
    "past day",
    "invalid date",
    "several dates",
    "beyond horizon",
    "another day",
    "name not said",
    "unclear change",
    "bad quantity",
]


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

    # "other chat" is the guard's own reason, which the model is never offered: a chat the kitchen takes no orders in.
    reason: IgnoreReason | Literal["other chat"]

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


@dataclass(frozen=True)
class Blocked:
    """The guard stopped the event: no order may change. A Zalo message becomes a note for staff, on the day it names
    if it names one; the chef is told that the command failed. The reason is a fixed phrase, never anyone's words."""

    reason: BlockReason
    date: dt.date | None = None

    def __str__(self) -> str:
        return f"blocked: reason={self.reason} date={self.date}"


Decision = RecordOrder | IgnoreMessage | KitchenCommand | NotACommand | Blocked

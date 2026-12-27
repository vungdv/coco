"""What the agent decided about one event. The worker carries it out, and the evals grade it
(docs/architecture/agent-evals.md). As text it can hold a customer's words, for the evals' report of invented cases: the
log picks its fields itself (assistant.telemetry.log)."""

import datetime as dt
from dataclasses import dataclass
from typing import Literal

Op = Literal["add", "reduce", "set", "cancel", "note"]
IgnoreReason = Literal["chat", "question", "receipt", "thanks", "past", "several", "other"]
VoiceOp = Literal["total", "add", "reduce", "cancel", "delete"]
GuardIgnoreReason = Literal["other chat", "no sender"]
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
    """A customer's message is a pre-order, a change to one, or a wish about the meal (op "note")."""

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
    """A customer's message is not a pre-order."""

    # The guard's own reasons, which the model is never offered: "other chat", a chat the kitchen takes no orders in,
    # and "no sender", a message with no sender name, which the order book cannot save (preorder 5.3).
    reason: IgnoreReason | GuardIgnoreReason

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
    """The guard stopped the event: no order may change. A customer's message becomes a note for staff, on the day
    it names if it names one; the chef is told that the command failed. The reason is a fixed phrase, never anyone's
    words."""

    reason: BlockReason
    date: dt.date | None = None

    def __str__(self) -> str:
        return f"blocked: reason={self.reason} date={self.date}"


Decision = RecordOrder | IgnoreMessage | KitchenCommand | NotACommand | Blocked

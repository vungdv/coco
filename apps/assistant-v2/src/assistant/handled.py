"""What became of one event: the status and the reason that the log keeps (order-intake 2.1, 2.2). Each kind's handler
makes it, and the worker logs it. It holds fixed labels and numbers, never a message, a name or a note (Q-SEC-4)."""

from dataclasses import dataclass
from typing import Literal

from assistant.order_book import AppliedLine

Status = Literal["done", "not_an_order", "not_applied", "skipped", "failed"]


@dataclass(frozen=True)
class Handled:
    """`done` means that a line is in the order book: an order, a change, or a note, as `applied` says. With any other
    status the event made no line."""

    status: Status
    reason: str | None = None  # a fixed label: why there is no line, or why the line is a note
    applied: AppliedLine | None = None
    answered: bool | None = None  # whether the chef was sent an answer; None for a kind that wants none

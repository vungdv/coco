"""What became of one event: the status and the reason that the log keeps (order-intake 2.1, 2.2). Each kind's handler
makes it, and the worker logs it. It holds fixed labels and numbers, never a message, a name or a note (Q-SEC-4)."""

from dataclasses import dataclass
from typing import Literal, NamedTuple

from assistant.order_book import AppliedLine

Status = Literal["done", "not_an_order", "not_applied", "skipped", "failed"]
Line = Literal["order", "note", "replay", "none"]


class Outcome(NamedTuple):
    """What monitoring counts of one handled event (monitoring 2.2 to 2.4). Each kind's handler lists all of its own, so
    that each is sent as zero before it first happens (2.7)."""

    status: Status
    reason: str | None
    line: Line


@dataclass(frozen=True)
class Handled:
    """`done` means that a line is in the order book: an order, a change, or a note, as `applied` says. With any other
    status the event made no line."""

    status: Status
    reason: str | None = None  # a fixed label: why there is no line, or why the line is a note
    applied: AppliedLine | None = None
    answered: bool | None = None  # whether the chef was sent an answer; None for a kind that wants none

    @property
    def succeeded(self) -> bool:
        """The event was handled as it should be, also when it rightly made no order, such as small talk."""
        return self.status in ("done", "skipped", "not_an_order")

    @property
    def outcome(self) -> Outcome:
        return Outcome(self.status, self.reason, self._line())

    def _line(self) -> Line:
        """`order` is a new order or a change; `replay` a line the order book already had, so it is no second order."""
        if self.applied is None or self.applied.result in ("conflict", "not applied"):
            return "none"
        if self.applied.result == "replay":
            return "replay"
        return "note" if self.applied.op == "note" else "order"

"""What the Assistant does with a decision about a customer's message: it saves the message's order line in the order
book (docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.2 and 3.4)."""

from typing import get_args

from assistant.decision import (
    Blocked,
    BlockReason,
    Decision,
    GuardIgnoreReason,
    IgnoreMessage,
    IgnoreReason,
    RecordOrder,
)
from assistant.event import CloudEvent
from assistant.handled import Handled, Outcome
from assistant.order_book import AppliedLine, OrderBook, OrderLine
from assistant.preorder.lines import order_line
from assistant.preorder.question import question
from assistant.question import Question

# Every reason `_why_a_note` gives; None is a wish about the meal.
_NOTE_REASONS = (
    None,
    *get_args(BlockReason),
    *get_args(IgnoreReason),
    "no open order",
    "several orders",
    "no sender id",
)


class PreorderHandler:
    intent = "preorder"
    version = 1  # raise it when the guard, the prompt, the answers or the lines of a message change

    channel = "zalo"
    outcomes = (
        Outcome("done", None, "order"),
        *(Outcome("done", reason, "note") for reason in _NOTE_REASONS),
        *(Outcome("done", reason, "replay") for reason in _NOTE_REASONS),
        *(Outcome("skipped", reason, "none") for reason in get_args(GuardIgnoreReason)),
        Outcome("not_an_order", "no words", "none"),
        Outcome("not_applied", "no open order", "none"),
        Outcome("not_applied", "conflict", "none"),
        Outcome("failed", "no usable answer", "none"),
    )

    def __init__(self, order_book: OrderBook) -> None:
        self._order_book = order_book

    def question(self, event: CloudEvent) -> Question:
        return question(event)

    def too_late(self, event: CloudEvent) -> Handled | None:
        """A customer's message has no deadline: it is saved whenever the Assistant can."""
        return None

    def handle(self, event: CloudEvent, decision: Decision) -> Handled:
        """Save the message's line, when the decision makes one. Raises when the order book does not take the line."""
        line = order_line(event, decision)
        if line is None:
            if isinstance(decision, IgnoreMessage) and decision.reason in get_args(GuardIgnoreReason):
                return Handled("skipped", decision.reason)
            return Handled("not_an_order", "no words")  # preorder 2.6: a note needs words
        applied = self._order_book.add_line(line)
        match applied.result:
            case "stored" | "replay":
                return Handled("done", _why_a_note(decision, line, applied), applied)
            case "not applied":  # preorder 4.9
                return Handled("not_applied", "no open order", applied)
            case "conflict":  # preorder 6.7: the first line stands
                return Handled("not_applied", "conflict", applied)

    def no_answer(self, event: CloudEvent) -> Handled:
        """Nothing is done with a message the model gave no decision about."""
        return Handled("failed", "no usable answer")


def _why_a_note(decision: Decision, line: OrderLine, applied: AppliedLine) -> str | None:
    """Why a message was saved as a note (preorder 2.6), or None for an order, a change, or a wish about the meal."""
    if applied.op != "note":
        return None
    if isinstance(decision, Blocked | IgnoreMessage):
        return decision.reason
    if line.op != "note":
        return "no open order"  # 4.9: the order book kept the change as a note
    if isinstance(decision, RecordOrder) and decision.multiple_orders:
        return "several orders"
    if isinstance(decision, RecordOrder) and decision.op != "note":
        return "no sender id"  # 5.5: a change of the shop's own that cannot be guarded
    return None

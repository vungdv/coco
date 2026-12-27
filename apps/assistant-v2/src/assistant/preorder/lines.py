"""A decision about a customer's message as the order line the current assistant's resolver would write for it
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.2). Pure: it never calls the order book.

Every customer message makes a line, so the kitchen sees it: what is not an order is a note (preorder 2.4, 2.6). Only a
message the guard ignored, from a chat the kitchen takes no orders in or with no sender name, and a note with no words,
make none.
"""

import datetime as dt
from dataclasses import replace
from typing import get_args

from assistant.decision import Blocked, Decision, GuardIgnoreReason, IgnoreMessage, RecordOrder
from assistant.event import CloudEvent
from assistant.order_book import LineOp, OrderLine
from assistant.preorder import text_and_day

SOURCE = "zalo"
MESSAGE_MAX_UNITS = 2000  # the Order API's limit (preorder 2.3), in UTF-16 code units, as JavaScript counts a length


def order_line(event: CloudEvent, decision: Decision) -> OrderLine | None:
    """The line for a customer's message and the decision about it, or None when it makes no line."""
    if isinstance(decision, IgnoreMessage) and decision.reason in get_args(GuardIgnoreReason):
        return None
    text, written = text_and_day(event)
    assert event.time is not None  # text_and_day has checked it
    data = event.data
    own = bool(data.get("is_self"))
    note = OrderLine(
        source=SOURCE,
        external_id=event.id,  # preorder 6.1: a message read again is a replay
        op="note",
        customer_name=str(data.get("sender", "")).strip(),
        customer_id=event.subject,  # zalo:<uid>; absent for the shop's own messages and unknown senders (5.1, 5.6)
        delivery_date=written,  # 3.2: no day named is the day the message was written
        placed_at=event.time,  # 5.4: when the customer wrote it
        message=_within_limit(text),
        note_opens_order=not own,  # 2.6; the shop's own chat never opens an order (5.5)
    )
    if isinstance(decision, RecordOrder):
        return _record(note, decision, own=own, sender_known=event.subject is not None)
    if isinstance(decision, Blocked):  # 2.6, 3.3 to 3.5: on the day the guard kept
        return _as_note(note, decision.date or written)
    if isinstance(decision, IgnoreMessage):  # 2.4, 2.6
        return _as_note(note, written)
    raise ValueError(f"a customer's message cannot be decided as {type(decision).__name__}")


def _record(note: OrderLine, decision: RecordOrder, *, own: bool, sender_known: bool) -> OrderLine | None:
    day = decision.date or note.delivery_date
    if decision.op == "note" or decision.multiple_orders:  # 4.10; 2.6: several orders are for staff to split
        return _as_note(note, day)
    if own and not sender_known and decision.op != "add":  # 5.5: no sender id to guard a change with
        return _as_note(note, day)
    if decision.op == "cancel" or (decision.op == "set" and decision.qty == 0):  # 4.4, 4.11
        return _change(note, day, "cancel", None, own=own)
    if decision.op == "add":  # 2.1, 4.1
        return replace(note, op="add", quantity=decision.qty, delivery_date=day, note_opens_order=False)
    return _change(note, day, decision.op, decision.qty, own=own)  # 4.2, 4.3


def _change(note: OrderLine, day: dt.date, op: LineOp, qty: int | None, *, own: bool) -> OrderLine:
    # 4.9: a customer's change with nothing open is stored as a note, so it still reaches the kitchen.
    return replace(
        note, op=op, quantity=qty, delivery_date=day, note_opens_order=False, on_no_open_order=None if own else "note"
    )


def _as_note(note: OrderLine, day: dt.date) -> OrderLine | None:
    return replace(note, delivery_date=day) if note.message.strip() else None  # 2.6: a note needs words


def _within_limit(text: str) -> str:
    """The longest start of the words the Order API takes. It counts a length as JavaScript does, so an emoji, or any
    other character beyond the first 65,536, counts as two. A cut never splits one in half: a half is left out."""
    return text.encode("utf-16-le")[: MESSAGE_MAX_UNITS * 2].decode("utf-16-le", errors="ignore")

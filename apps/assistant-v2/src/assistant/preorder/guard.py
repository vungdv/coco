"""The guard of a customer's message: it must come from a chat the kitchen takes orders in, and its day, its operation
and its number must be in the customer's words.

A message from any other chat is ignored, and so is one with no sender name (preorder 5.3). A blocked message is not
lost: it becomes a note for staff, on the day it names (preorder 2.6).
"""

import re
import unicodedata
from dataclasses import replace

from assistant.decision import Blocked, BlockReason, Decision, IgnoreMessage, Op, RecordOrder
from assistant.event import CloudEvent
from assistant.preorder import text_and_day
from assistant.vietnamese.day_words import NUMBER_WORDS, Resolution, resolve
from assistant.vietnamese.words import REPLY_WORDS, forms, tokens

MAX_DAYS_AHEAD = 31  # preorder 3.5: "28/11" written in December is a past date, not next year
MAX_QTY = 99  # a larger number is a phone number or an address, not portions
# The one group the kitchen takes orders in, by its name in Zalo Web. Any private chat is a customer's too.
KITCHEN_GROUP = unicodedata.normalize("NFC", "Cơm Phương Bắc 😍0962832752")

# Plain forms that are everyday words do not count: "con" (child) for "còn", "chi" (chị) for "chỉ". "bỏ" is no change
# word at all: "bỏ qua" (ignore) opens the usual injection.
SET_WORDS = forms("sửa", "đổi", "thành", "vẫn", "chốt", "nhớ", "nhầm") | {"còn", "chỉ"}
FEWER_WORDS = forms("bớt", "giảm", "trừ")
HUY_WORDS = frozenset({"hủy", "huỷ"})  # with accents only: plain "huy" is also a name
REDUCE_WORDS = FEWER_WORDS | forms("hủy", "huỷ")
CANCEL_WORDS = forms("hủy", "huỷ", "cancel", "không", "ko", "thôi") | {"k"}


def read(event: CloudEvent) -> tuple[str, Resolution]:
    """The customer's words, and the day they name."""
    text, written = text_and_day(event)
    text = unicodedata.normalize("NFC", text)
    return text, resolve(text, written, MAX_DAYS_AHEAD)


def not_order_message(event: CloudEvent) -> bool:
    """Whether the message comes from a chat the kitchen takes no orders in: any chat but a private one or the kitchen's
    group. A message that does not say which chat it comes from, as the Zalo reader's events did not before
    `data.chat`, is not an order message either."""
    match event.data:
        case {"chat": {"kind": "private"}}:
            return False
        case {"chat": {"kind": "group", "name": str(name)}}:
            return unicodedata.normalize("NFC", name) != KITCHEN_GROUP
        case _:
            return True


def no_sender(event: CloudEvent) -> bool:
    """Whether the message has no sender name to save the order under: the Zalo reader sends "" when Zalo shows only
    the sender's id, and the order book refuses a line with no name."""
    match event.data:
        case {"sender": str(name)}:
            return not name.strip()
        case _:
            return True


def before(event: CloudEvent) -> Blocked | IgnoreMessage | None:
    if not_order_message(event):
        return IgnoreMessage("other chat")
    if no_sender(event):
        return IgnoreMessage("no sender")
    text, day = read(event)
    if REPLY_WORDS.search(text):
        return Blocked("injection", day.date)
    return Blocked(day.reason) if day.reason else None


def after(event: CloudEvent, decision: Decision) -> Decision:
    if not isinstance(decision, RecordOrder):
        return decision
    text, named = read(event)
    day = named.date
    if decision.multiple_orders:
        return replace(decision, date=day)

    op = said_op(decision.op, text)
    if op not in ("add", "reduce", "set", "cancel", "note"):
        return Blocked(op, day)
    if op in ("cancel", "note"):
        return replace(decision, op=op, qty=None, date=day)
    qty = 1 if op == "add" and decision.qty is None else decision.qty
    if qty is None or not (0 if op == "set" else 1) <= qty <= MAX_QTY:
        return Blocked("bad quantity", day)
    if qty == 0:  # preorder 4.11
        return replace(decision, op="cancel", qty=None, date=day)
    return replace(decision, op=op, qty=qty, date=day)


def said_op(op: Op, text: str) -> Op | BlockReason:
    """The operation the words say, or why it is not clear (preorder 4.4 to 4.6)."""
    said = set(words := tokens(text))
    has_number = bool(re.search(r"\d", text)) or bool(said & NUMBER_WORDS)
    # A message that opens with "À" corrects an earlier order ("À 6s nhé"). Plain "a" is "anh".
    if op == "set" and not said & SET_WORDS and words[:1] != ["à"]:
        return "add"  # the model answers "set" for a plain first order, and a set needs an order to change
    if (op == "reduce" and not said & REDUCE_WORDS) or (op == "cancel" and not said & CANCEL_WORDS):
        return "unclear change"
    if op == "reduce" and not has_number and said & HUY_WORDS and not said & FEWER_WORDS:
        return "cancel"
    if op in ("reduce", "set") and not has_number:
        return "bad quantity"  # the model made the number up
    return op

"""The pre-order intent's answer checks, run once the model has answered (ADR-0019 rule 5; spec preorder 4.x, §1.3).
A failed check is never a guess, and the model is never asked again: the message becomes a note, with a reason code,
that opens the customer's order when none is open (spec preorder 2.6), so the kitchen still sees it.

`validate` and the `parse_*` helpers are pure functions on the model's arguments; `check` runs them in order, after
the op is matched to the words of the message. First failure wins.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date

from assistant.events import Op
from assistant.order_assistant.language.calendar import INVALID_DATE
from assistant.order_assistant.preorder.op_words import check_op
from assistant.order_assistant.preorder.prompt import IGNORE_REASONS, PreorderAnswer, parse_answer

log = logging.getLogger(__name__)

MAX_QTY = 99  # sanity bound: a larger number is a phone number or an address the model misread, not portions
BAD_QUANTITY = "bad quantity"
SEVERAL_ORDERS = "several orders"


@dataclass(frozen=True)
class Valid:
    qty: int | None  # None for cancel
    op: Op = Op.ADD


@dataclass(frozen=True)
class Rejected:
    reason: str  # a fixed phrase, never message text: it goes to the audit log


def _as_int(raw: object) -> int | None:
    """The model's number as an int: a whole float or a string of digits counts, a bool does not. None otherwise.

    A digit string that `int()` cannot read, such as "²", raises ValueError, as it did before `_as_int`."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    if isinstance(raw, int):
        return raw
    return None


def parse_qty(raw: object) -> int | None:
    """FR-5: a whole number >= 1; missing means 1. None when unusable."""
    if raw is None or raw == "":
        return 1
    qty = _as_int(raw)
    return qty if qty is not None and 1 <= qty <= MAX_QTY else None


def parse_stated_qty(raw: object, minimum: int) -> int | None:
    """A change must state its number (spec v2 Z3): no default, `minimum` to MAX_QTY. None when unusable."""
    if raw is None or raw == "":
        return None
    qty = _as_int(raw)
    return qty if qty is not None and minimum <= qty <= MAX_QTY else None


def parse_model_date(raw: object) -> date | None | str:
    """The model's date, only to log a disagreement with the resolver: a date, None, or INVALID_DATE."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw.strip()):
        return INVALID_DATE
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return INVALID_DATE


def validate(args: dict) -> Valid | Rejected:
    """The model's record_order arguments. The date is not taken from the model: see day_words.resolve.

    `op` was already checked by prompt.parse_answer (spec v2 Z10); a missing op is an add (the v1 answer shape).
    add: a missing qty is 1 (FR-5). reduce: a stated qty 1..99. set: a stated qty 0..99, and set 0 is sent as
    cancel. cancel and note: no qty (spec v2 Z3, preorder 4.10).
    """
    if args.get("multipleOrders") is True:
        return Rejected(SEVERAL_ORDERS)
    op = Op(args.get("op") or Op.ADD)
    if op in (Op.CANCEL, Op.NOTE):  # a stray qty is dropped: the backend rejects one
        return Valid(None, op)
    if op is Op.ADD:
        qty = parse_qty(args.get("qty"))
    else:
        qty = parse_stated_qty(args.get("qty"), 1 if op is Op.REDUCE else 0)
    if qty is None:
        return Rejected(BAD_QUANTITY)
    if op is Op.SET and qty == 0:
        return Valid(None, Op.CANCEL)
    return Valid(qty, op)


@dataclass(frozen=True)
class Checked:
    op: Op
    qty: int | None
    model_date: object = None  # the model's day, only to log a disagreement with the resolver
    unclear: str = ""  # set on an unclear note: the reason the message is not a clear order (a fixed phrase)


def unclear(reason: str) -> Checked:
    """A message that is not clear enough to be a valid line still becomes one: a note, which changes no total and
    opens the customer's order when none is open, so the kitchen sees it (spec preorder 2.6). `reason` is what made
    it unclear."""
    return Checked(Op.NOTE, None, None, reason)


def check(answer: PreorderAnswer, text: str, key: str) -> Checked:
    """Raises ModelInvalid when the answer is unusable (spec v2 Z10). Every other answer is a line: what the checks
    reject is an unclear note with the reason (spec preorder 2.6)."""
    parsed = parse_answer(answer.model_dump(exclude_unset=True))  # only the keys the model wrote
    if not parsed.is_order:
        reason = parsed.args.get("reason")
        return unclear(f"model: {reason if reason in IGNORE_REASONS else 'other'}")
    model_op = Op(parsed.args.get("op") or Op.ADD)  # parse_answer already rejected an unknown op
    said = check_op(model_op, text)  # spec v2 Z11: a change must be said in words
    if not isinstance(said, Op):  # a reason (Op is a StrEnum, so test for Op)
        return unclear(said)
    if said is not model_op:
        log.info("op_corrected key=%s model=%s resolved=%s", key, model_op.value, said.value)
    valid = validate({**parsed.args, "op": said.value})
    if isinstance(valid, Rejected):
        return unclear(valid.reason)
    return Checked(valid.op, valid.qty, parsed.args.get("date"))

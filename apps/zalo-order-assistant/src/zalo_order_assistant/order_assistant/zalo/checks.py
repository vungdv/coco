"""The `zalo` intent's answer checks, run once the model has answered (ADR-0019 rule 5; spec zalo-intake 4.x). A
failed check is a reject with a reason code, never a guess, and the model is never asked again."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from zalo_order_assistant.events import Op
from zalo_order_assistant.intake_queue.port import Outcome
from zalo_order_assistant.order_assistant.outcomes import not_an_order
from zalo_order_assistant.order_assistant.zalo.op_words import check_op
from zalo_order_assistant.order_assistant.zalo.prompt import IGNORE_REASONS, ZaloAnswer, parse_answer
from zalo_order_assistant.order_assistant.zalo.validate import Rejected, validate

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Checked:
    op: Op
    qty: int | None
    model_date: object = None  # the model's day, only to log a disagreement with the resolver


def check(answer: ZaloAnswer, text: str, key: str) -> Checked | Outcome:
    """Raises ModelInvalid when the answer is unusable (spec v2 Z10)."""
    parsed = parse_answer(answer.model_dump(exclude_unset=True))  # only the keys the model wrote
    if not parsed.is_order:
        reason = parsed.args.get("reason")
        return not_an_order(f"model: {reason if reason in IGNORE_REASONS else 'other'}")
    model_op = Op(parsed.args.get("op") or Op.ADD)  # parse_answer already rejected an unknown op
    said = check_op(model_op, text)  # spec v2 Z11: a change must be said in words
    if not isinstance(said, Op):  # a reason (Op is a StrEnum, so test for Op)
        return not_an_order(said)
    if said is not model_op:
        log.info("op_corrected key=%s model=%s resolved=%s", key, model_op.value, said.value)
    valid = validate({**parsed.args, "op": said.value})
    if isinstance(valid, Rejected):
        return not_an_order(valid.reason)
    return Checked(valid.op, valid.qty, parsed.args.get("date"))

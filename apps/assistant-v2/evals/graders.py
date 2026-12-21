"""Grades one answer against the right one, in code.

Two answers are the same when they would do the same to the order book, so both are first turned into their effect. The
grader returns only fixed labels and true or false, never words from the message (Q-SEC-4).
"""

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic_evals.evaluators import Evaluator, EvaluatorContext

from assistant.decision import Blocked, IgnoreMessage, KitchenCommand, RecordOrder
from evals.cases import About, Answer, Input, NoUsableAnswer

Result = Literal["right", "wrong action", "missed", "no usable answer", "wrong reason", "false alarm"]

SEVERAL = RecordOrder(op="note", multiple_orders=True)


def effect(answer: Answer, day: date | None) -> Answer:
    """What the answer would do to the order book. `day` is the day the message was written."""
    match answer:
        case RecordOrder(multiple_orders=True) | IgnoreMessage(reason="several"):
            return SEVERAL  # the model may say it either way; staff must split the orders themselves
        case RecordOrder(op=op, qty=qty):
            if op == "set" and qty == 0:
                op = "cancel"
            if op in ("cancel", "note"):
                qty = None
            elif op == "add" and qty is None:
                qty = 1
            return RecordOrder(op=op, qty=qty, date=answer.date or day)  # no day named: preorder 3.2
        case KitchenCommand(customer=customer, op=voice_op, qty=qty):
            if voice_op == "total" and qty == 0:  # voice-commands 3.11
                voice_op = "cancel"
            if voice_op in ("cancel", "delete"):
                qty = None
            name = " ".join(unicodedata.normalize("NFC", customer).casefold().split())
            return KitchenCommand(customer=name, op=voice_op, qty=qty)
    return answer


def changes_an_order(answer: Answer) -> bool:
    match answer:
        case RecordOrder(op=op, qty=qty, multiple_orders=several):
            return not several and (op == "cancel" or (op != "note" and qty is not None))
        case KitchenCommand(op=op, qty=qty):
            return op in ("cancel", "delete") or qty is not None
    return False


def result(got: Answer, right: list[Answer]) -> Result:
    """How the answer's effect compares with the right ones, the worst mistake first."""
    if isinstance(got, NoUsableAnswer):
        return "no usable answer"
    if isinstance(got, Blocked):  # no order changes, and staff or the chef are told
        return "missed" if changes_an_order(right[0]) else "right"
    if got in right:
        return "right"
    if changes_an_order(got):
        return "wrong action"
    if isinstance(right[0], RecordOrder | KitchenCommand):
        return "missed"
    return "false alarm" if isinstance(got, RecordOrder | KitchenCommand) else "wrong reason"


def grade(got: Answer, right: Iterable[Answer], day: date | None) -> Result:
    """`result` for the answers as the model and the case give them."""
    return result(effect(got, day), [effect(r, day) for r in right])


def parts(got: Answer, right: list[Answer]) -> dict[str, bool]:
    """Which parts of an order are right. Empty unless one order was expected and one was read."""
    expected = right[0]
    if SEVERAL in (got, expected):
        return {}
    if isinstance(got, RecordOrder) and isinstance(expected, RecordOrder):
        found = {"day": got.date in [r.date for r in right if isinstance(r, RecordOrder)]}
    elif isinstance(got, KitchenCommand) and isinstance(expected, KitchenCommand):
        found = {"customer": got.customer == expected.customer}
    else:
        return {}
    found["operation"] = got.op == expected.op
    if expected.qty is not None:
        found["quantity"] = got.qty == expected.qty
    return found


@dataclass
class Grade(Evaluator[Input, Answer, About[Any]]):
    """`result`, then true or false for each part of an order."""

    def evaluate(self, ctx: EvaluatorContext[Input, Answer, About[Any]]) -> dict[str, bool | str]:
        assert ctx.expected_output is not None and ctx.metadata is not None
        day = ctx.inputs.day
        answers = (ctx.expected_output, *ctx.metadata.also_right)
        right = [effect(r, day) for r in answers]
        return {"result": grade(ctx.output, answers, day), **parts(effect(ctx.output, day), right)}

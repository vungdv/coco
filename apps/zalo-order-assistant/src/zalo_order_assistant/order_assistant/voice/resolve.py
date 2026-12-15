"""The `voice` intent's resolver: from a checked command to the order line to send, the one fallback line, and the
answer for a stored line (spec v3 V2, V7, V8, §4.4)."""

from __future__ import annotations

from dataclasses import replace

from zalo_order_assistant.contracts.voice_command import Command
from zalo_order_assistant.events import Op, Order
from zalo_order_assistant.order_assistant.voice.names import Ambiguous, Match, NoMatch
from zalo_order_assistant.order_assistant.voice.types import Parsed, VoiceRejection

SOURCE = "voice"
_OPS = {"total": Op.SET, "add": Op.ADD, "reduce": Op.REDUCE, "cancel": Op.CANCEL, "delete": Op.DELETE}


def plan(command: Command, parsed: Parsed, who: Match | NoMatch | Ambiguous) -> Order | VoiceRejection:
    if isinstance(who, Ambiguous):
        return VoiceRejection("ambiguous", parsed.customer, who.names)
    if isinstance(who, Match):
        name, customer_id = who.customer_name, who.customer_id
    elif parsed.op in ("total", "add"):  # a walk-in: the backend keys it by the name
        name, customer_id = " ".join(w[:1].upper() + w[1:] for w in parsed.customer.split()), ""
    else:
        return VoiceRejection("not_found", parsed.customer)
    op, qty = _OPS[parsed.op], parsed.qty
    if op is Op.SET and qty == 0:
        op, qty = Op.CANCEL, None
    return Order(
        key=command.id,
        who=name,
        qty=qty,
        date=command.delivery_date,
        message=command.transcript,
        placed_at=command.created_at,
        customer_id=customer_id,
        op=op,
        source=SOURCE,
    )


def add_instead(order: Order) -> Order:
    """V8: "<name>, N suất" with nothing open is a new order, under the same idempotency key."""
    return replace(order, op=Op.ADD)


def done_result(body: dict) -> dict:
    """The `result` of a done command, from the Order API's answer (§4.4)."""
    line = body["line"]
    return {
        "op": line["op"],
        "order_id": body["id"],
        "customer_name": body["customer_name"],
        "quantity": body["quantity"],
        "delta": line["quantity"],
    }

"""A decision about a spoken command as the order line it adds, or why it adds none
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.3). Pure: it never calls the order book."""

import unicodedata

from assistant.decision import Blocked, Decision, KitchenCommand, NotACommand, VoiceOp
from assistant.order_book import LineOp, OrderLine
from assistant.voice.command import Command
from assistant.voice.names import Ambiguous, find_customer
from assistant.voice.outcome import Failed

SOURCE = "voice"
OPS: dict[VoiceOp, LineOp] = {
    "total": "set",
    "add": "add",
    "reduce": "reduce",
    "cancel": "cancel",
    "delete": "delete",
}


def order_line(command: Command, decision: Decision) -> OrderLine | Failed:
    if isinstance(decision, NotACommand | Blocked):  # 2.2, 3.8, 3.9
        return Failed("not_understood", decision.reason)
    if not isinstance(decision, KitchenCommand):
        raise ValueError(f"a spoken command cannot be decided as {type(decision).__name__}")

    who = find_customer(decision.customer, command.customers)
    if isinstance(who, Ambiguous):  # 4.2
        return Failed("ambiguous", decision.customer, who.names)
    if who is None and decision.op not in ("total", "add"):  # 4.4
        return Failed("not_found", decision.customer)
    return OrderLine(
        source=SOURCE,
        external_id=command.id,  # 7.1: a command handled again is a replay
        op=OPS[decision.op],
        quantity=decision.qty,
        customer_name=who.name if who else _new_name(decision.customer),  # 4.1, 4.3
        customer_id=who.id if who else None,
        delivery_date=command.delivery_date,  # 2.1
        placed_at=command.spoken_at,
        message=command.transcript,
        # 3.2: a number for a customer with nothing open is a new order. The guard has made a total of 0 a cancel.
        on_no_open_order="add" if decision.op == "total" else None,
    )


def _new_name(spoken: str) -> str:
    """The name for a new customer: each word starts with a capital, as speech recognition may not write them."""
    return " ".join(w[:1].upper() + w[1:] for w in unicodedata.normalize("NFC", spoken).split())

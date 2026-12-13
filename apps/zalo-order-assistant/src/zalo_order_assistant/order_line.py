"""The stored line: an `Order` as the JSON the intake queue keeps between `mark_sent` and `close`.

A later attempt rebuilds the same `Order` from it and re-sends it with the same key, without asking the model again
(order-intake 2.design.md "mark_sent"). It holds the message text, so the queue erases it on `close`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from zalo_order_assistant.events import Op, Order


def order_to_line(order: Order) -> dict[str, Any]:
    return {
        "key": order.key,
        "who": order.who,
        "qty": order.qty,
        "date": order.date,
        "message": order.message,
        "placed_at": order.placed_at.isoformat(),
        "customer_id": order.customer_id,
        "op": order.op.value,
        "source": order.source,
    }


def order_from_line(line: dict[str, Any]) -> Order:
    return Order(
        key=line["key"],
        who=line["who"],
        qty=line["qty"],
        date=line["date"],
        message=line["message"],
        placed_at=datetime.fromisoformat(line["placed_at"]),
        customer_id=line["customer_id"],
        op=Op(line["op"]),
        source=line["source"],
    )

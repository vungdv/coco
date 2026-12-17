"""The stored line: an `Order` as the JSON the intake queue keeps between `checkpoint` and `ack`.

A later attempt rebuilds the same `Order` from it and re-sends it with the same key, without asking the model again
(order-intake 2.design.md "checkpoint"). It holds the message text, so the queue erases it on `ack`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from assistant.events import Op, Order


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
        "opens_order": order.opens_order,
        "unclear": order.unclear,
        "on_no_open_order": order.on_no_open_order.value if order.on_no_open_order else None,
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
        opens_order=line.get("opens_order", False),  # a line stored before the field: a note did not open
        unclear=line.get("unclear", ""),
        on_no_open_order=Op(line["on_no_open_order"]) if line.get("on_no_open_order") else None,
    )

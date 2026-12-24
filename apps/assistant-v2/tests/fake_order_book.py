"""A stand-in for the order book behind the `OrderBook` port. It keeps the rules the handler relies on: a line's key is
(source, external_id), the same line again is a replay and other content under the key is a conflict, and a change
with no open order and no fallback is not applied. A read answers the open orders it is given, as they stood when the
message was written, and keeps what it was asked."""

import datetime as dt
from dataclasses import dataclass, field
from typing import Literal

from assistant.order_book import AppliedLine, OpenOrder, OrderLine

CONFLICT = AppliedLine("conflict")


@dataclass
class FakeOrderBook:
    lines: list[OrderLine] = field(default_factory=list)  # every line stored, in order
    totals: dict[tuple[str, dt.date], int] = field(default_factory=dict)  # (customer, day) -> total of an open order
    open: dict[str, list[OpenOrder]] = field(default_factory=dict)  # customer -> open orders, earliest first
    reads: list[tuple[str, dt.date, dt.datetime]] = field(default_factory=list)  # (customer, from day, as of)

    def open_orders(self, customer_id: str, from_day: dt.date, as_of: dt.datetime) -> list[OpenOrder]:
        self.reads.append((customer_id, from_day, as_of))
        return [o for o in self.open.get(customer_id, []) if o.delivery_date >= from_day]

    def add_line(self, line: OrderLine) -> AppliedLine:
        key = (line.customer_id or line.customer_name.lower(), line.delivery_date)
        same_key = (s for s in self.lines if (s.source, s.external_id) == (line.source, line.external_id))
        if stored := next(same_key, None):
            return self._applied("replay", line, line.op, self.totals.get(key, 0), 0) if stored == line else CONFLICT
        total = self.totals.get(key)
        op = line.op
        if total is None and op != "add" and not (op == "note" and line.note_opens_order):
            if line.on_no_open_order is None:
                return AppliedLine("not applied")
            op = line.on_no_open_order
        qty, before = line.quantity or 0, total or 0
        after = {"add": before + qty, "reduce": before - qty, "set": qty, "cancel": 0, "delete": 0}.get(op, before)
        self.totals[key] = after
        if op == "delete":
            del self.totals[key]
        self.lines.append(line)
        return self._applied("stored", line, op, after, after - before)

    @staticmethod
    def _applied(result: Literal["stored", "replay"], line: OrderLine, op: str, total: int, change: int) -> AppliedLine:
        order_id = f"order of {line.external_id}"
        return AppliedLine(result, line.delivery_date, total, op, order_id=order_id, change=change)

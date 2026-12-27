"""What the Assistant needs from the order book (docs/specs/order-ledger): the port. The handler adds lines; the Zalo
turn reads the customer's open orders. The adapter that reaches the real one, through the Order API, is in
assistant.adapters.order_book; tests pass a fake."""

import datetime as dt
from dataclasses import dataclass
from typing import Literal, Protocol

LineOp = Literal["add", "reduce", "set", "cancel", "delete", "note"]


@dataclass(frozen=True)
class OrderLine:
    """One line to add to a customer's order for a day, as the Order API's `LineRequest` names its fields. The pair
    (source, external_id) is the line's key: the same line sent again is a replay, never a second line."""

    source: str
    external_id: str
    op: LineOp
    customer_name: str
    delivery_date: dt.date
    placed_at: dt.datetime
    message: str
    quantity: int | None = None
    customer_id: str | None = None  # None: the order book keys the customer by name
    note_opens_order: bool = False  # a note opens an order of 0 when none is open (order-ledger 4.4)
    on_no_open_order: Literal["add", "note"] | None = None  # what a change stores when no order is open (10)


@dataclass(frozen=True)
class AppliedLine:
    """What the order book did with a line. It holds the order's id, day and total, the op stored and the change it
    made, never a message, a name or a note (Q-SEC-4)."""

    result: Literal["stored", "replay", "conflict", "not applied"]
    delivery_date: dt.date | None = None
    total: int | None = None
    op: str | None = None
    order_id: str | None = None
    change: int | None = None  # what the line added to the total, or took off it


@dataclass(frozen=True)
class EarlierMessage:
    """A message that is already in an order, and what it did to it. `text` is the customer's words: it goes to the
    model only, never to a log or a trace (Q-SEC-4)."""

    placed_at: dt.datetime
    text: str
    op: LineOp
    change: int  # what it added to the total, or took off it


@dataclass(frozen=True)
class OpenOrder:
    """One of the customer's open orders, as it stood at a time (order-ledger 11). It never holds a name."""

    delivery_date: dt.date
    total: int
    portion_lines: int  # the lines that add, reduce, set or cancel; 0 means the order holds only notes
    messages: tuple[EarlierMessage, ...] = ()  # earliest first; empty while the Order API does not answer them


class OrderBook(Protocol):
    """Both calls raise Unavailable when the order book is down or refuses the key, and InvalidEvent when it
    refuses what the event asks of it (assistant.failures)."""

    def add_line(self, line: OrderLine) -> AppliedLine:
        """Add the line, in the current trace. `stored` and `replay` carry the order the line went to; `conflict` means
        the key was used with other content, and the first line stands (preorder 6.7); `not applied` means there was
        no open order to change (4.9). Raises on any other answer."""
        ...

    def open_orders(self, customer_id: str, from_day: dt.date, as_of: dt.datetime) -> list[OpenOrder]:
        """The customer's open orders whose day is `from_day` or later, earliest first, as they stood just before
        `as_of`: a line placed then or later is not counted (order-ledger 11.2), in the current trace. Raises when the
        order book cannot answer."""
        ...

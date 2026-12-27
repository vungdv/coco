"""The customer's open orders that their message is read with, as they stood when it was written
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 4.2; preorder 4.12, 4.13)."""

from dataclasses import dataclass
from datetime import date

from opentelemetry import trace

from assistant.event import CloudEvent
from assistant.order_book import OpenOrder, OrderBook
from assistant.preorder import text_and_day


@dataclass(frozen=True)
class CustomerOrders:
    """The orders shown to the model: from the day the message was written on, earliest first."""

    from_day: date
    orders: list[OpenOrder]


def load(event: CloudEvent, order_book: OrderBook) -> CustomerOrders | None:
    """The customer's open orders from the day the message was written on, as they stood just before its `time`, so
    neither its own line nor a later one counts. None for a message with no `subject`: it has no customer key to look
    up (4.13). An order that holds only notes is left out: chat opens an order of 0 (preorder 2.6), which the customer
    never made. The turn's span gets the counts, never the orders (Q-SEC-4)."""
    _, written = text_and_day(event)  # raises for an event with no time
    if not event.subject or event.time is None:
        return None
    answered = order_book.open_orders(event.subject, written, event.time)
    shown = [order for order in answered if order.portion_lines > 0]
    trace.get_current_span().set_attributes(
        {"assistant.open_orders.answered": len(answered), "assistant.open_orders.shown": len(shown)}
    )
    return CustomerOrders(written, shown)

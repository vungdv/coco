"""What the Assistant does with a decision about a Zalo message: it saves the message's order line in the order book
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.2 and 3.4)."""

from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.order_book import OrderBook
from assistant.zalo.lines import order_line


class ZaloHandler:
    def __init__(self, order_book: OrderBook) -> None:
        self._order_book = order_book

    def handle(self, event: CloudEvent, decision: Decision) -> str | None:
        """What the order book did with the message's line, or None when the decision makes no line. Raises when the
        order book does not take the line."""
        line = order_line(event, decision)
        return None if line is None else str(self._order_book.add_line(line))

    def no_answer(self, event: CloudEvent) -> None:
        """Nothing is done with a message the model gave no decision about."""
        return None

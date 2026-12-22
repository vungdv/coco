"""What the Assistant does with a decision about a spoken command. Nothing yet: the decision is only printed. Slice 2
of the delivery plan applies the command to the order book and answers the chef at the event's `replyto`
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.3)."""

from assistant.decision import Decision
from assistant.event import CloudEvent


class VoiceHandler:
    def handle(self, event: CloudEvent, decision: Decision) -> str | None:
        """None: nothing is done with a spoken command yet."""
        return None

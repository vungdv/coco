"""The loop that delivers the waiting events to the handler, one at a time, and removes each once it is handled. It
stops when no event is left."""

from assistant.event_queue import EventQueue
from assistant.handler import EventHandler

# In priority order, as the current assistant asks: while a spoken command waits, no Zalo message is taken.
INBOXES = ("inbox.voice", "inbox.zalo")


def run(queue: EventQueue, handler: EventHandler) -> None:
    """Handle every waiting event and print its line. An event is removed only once it is handled: when handling raises,
    the run stops and the event comes back when its lease runs out."""
    while delivery := queue.consume(INBOXES):
        print(handler.handle(delivery.event))
        queue.ack(delivery)

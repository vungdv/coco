"""The failures the worker knows (docs/specs/order-assistant/2.design-worker-failures.md, 2). An adapter turns its
library's errors into these, so a new component never changes the worker (ADR-0041). Any other error is unknown, and
the worker survives it too."""


class Failure(RuntimeError):
    """Something could not be done. The reason is a fixed label, such as "order book: HTTP 503". It is logged, so it
    never quotes an event, an answer or a library's message, which may hold a customer's words (Q-SEC-4)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Unavailable(Failure):
    """Something the Assistant needs is down, or refuses its key or its settings. The event is not the cause."""


class InvalidEvent(Failure):
    """This event can never work: it is refused in the same way each time."""

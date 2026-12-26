"""The failures the worker knows (docs/specs/order-assistant/2.design-worker-failures.md, 2). An adapter turns its
library's errors into these, so a new component never changes the worker (ADR-0041). Any other error is unknown, and
the worker survives it too."""


class Failure(RuntimeError):
    """Something could not be done. The reason is a fixed label, such as "order book: HTTP 503". It is logged, so it
    never quotes an event, an answer or a library's message, which may hold a customer's words (Q-SEC-4).

    `error_type` is the same for the numbers (monitoring 3.2): the part and what went wrong, such as
    "order_book.http_503". It is a fixed label too. A failure that gives none is counted by its class name."""

    def __init__(self, reason: str, error_type: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.error_type = error_type or type(self).__name__


class Unavailable(Failure):
    """Something the Assistant needs is down, or refuses its key or its settings. The event is not the cause."""


class InvalidEvent(Failure):
    """This event can never work: it is refused in the same way each time."""


def label(error: Exception) -> str:
    """What to log or answer about an error: the fixed reason of a failure the Assistant made itself, else the error's
    type. Never another error's message, which may quote a customer's words or a key."""
    return error.reason if isinstance(error, Failure) else type(error).__name__

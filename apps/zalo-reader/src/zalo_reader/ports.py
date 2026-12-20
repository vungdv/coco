"""The one interface the reader talks to: an event queue it publishes to. The reader reads nothing from it and knows
nothing of who reads the events."""

from __future__ import annotations

from typing import Any, Protocol

from zalo_reader.events import LoginQr


class QueueUnavailable(RuntimeError):
    """The queue cannot be reached, or refuses our key: every call would fail alike. Try again later."""


class PublishAborted(RuntimeError):
    """A stop ended the wait to publish again: the event was not published."""


class EventQueue(Protocol):
    def publish(self, queue: str, event: dict[str, Any]) -> None:
        """Put a CloudEvent in the named queue. Raises `QueueUnavailable` when the queue cannot take it now."""
        ...


class LoginQrUnavailable(RuntimeError):
    """The login QR store cannot take the call now (unreachable, key refused, rate limited, refused body). The next
    capture replaces what was meant to be stored, so the caller drops it."""


class LoginQrStore(Protocol):
    """Where the login QR code is kept for the restaurant's staff: one latest value, not a stream."""

    def put(self, qr: LoginQr) -> None:
        """Replace the stored code. Raises `LoginQrUnavailable`."""
        ...

    def clear(self) -> None:
        """Remove the stored code; fine when there is none. Raises `LoginQrUnavailable`."""
        ...

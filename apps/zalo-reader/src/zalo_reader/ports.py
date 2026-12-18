"""The one interface the reader publishes through."""

from __future__ import annotations

from typing import Protocol

from zalo_reader.events import Event


class Mediator(Protocol):
    def notify(self, event: Event) -> None:
        """Tell the consumer something happened. Safe from any thread."""
        ...

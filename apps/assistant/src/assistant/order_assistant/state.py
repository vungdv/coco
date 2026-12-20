"""The worker's own state: the line it stored for an event and the tries it counted, by the event's key, until the event
ends, and the systemic failures in a row, by channel.

In memory: it does not survive a restart, so a restarted worker asks the model again for an event it had already sent
(order-assistant 2.design.md "Worker state"). It is not the queue's: the queue never holds the worker's data.
"""

from __future__ import annotations

from typing import Any

from assistant.intake_queue import CloudEvent

Key = tuple[str, str]  # (source, id): what CloudEvents says identifies an event


def key_of(d: CloudEvent) -> Key:
    return d.source, d.id


class WorkerState:
    def __init__(self) -> None:
        self._lines: dict[Key, Any] = {}
        self._attempts: dict[Key, int] = {}
        self._systemic: dict[str, int] = {}

    def load(self, key: Key) -> Any | None:
        return self._lines.get(key)

    def save(self, key: Key, line: Any) -> None:
        self._lines[key] = line

    def delete(self, key: Key) -> None:
        self._lines.pop(key, None)
        self._attempts.pop(key, None)

    def attempts(self, key: Key) -> int:
        """The tries counted for the event so far."""
        return self._attempts.get(key, 0)

    def set_attempts(self, key: Key, n: int) -> None:
        self._attempts[key] = n

    def bump_systemic(self, channel: str) -> int:
        """Count one more systemic failure in a row for the channel: it counts no try of any event."""
        n = self._systemic[channel] = self._systemic.get(channel, 0) + 1
        return n

    def clear_systemic(self, channel: str) -> None:
        self._systemic.pop(channel, None)

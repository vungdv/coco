"""The worker's own state: the line it stored for an event, by the event's key, until the event ends.

In memory: it does not survive a restart, so a restarted worker asks the model again for an event it had already sent
(order-assistant 2.design.md "Worker state"). It is not the queue's: the queue never holds the worker's data.
"""

from __future__ import annotations

import threading
from typing import Any

from assistant.intake_queue import Delivery

Key = tuple[str, str, str]  # (queue, source, id): the key on which the queue drops duplicates


def key_of(d: Delivery) -> Key:
    return d.queue, d.event.source, d.event.id


class WorkerState:
    def __init__(self) -> None:
        self._lines: dict[Key, Any] = {}
        self._attempts: dict[Key, int] = {}
        self._lock = threading.Lock()  # the runner's thread writes, tests and a stop read

    def load(self, key: Key) -> Any | None:
        with self._lock:
            return self._lines.get(key)

    def save(self, key: Key, line: Any) -> None:
        with self._lock:
            self._lines[key] = line

    def delete(self, key: Key) -> None:
        with self._lock:
            self._lines.pop(key, None)
            self._attempts.pop(key, None)

    def attempts(self, key: Key) -> int:
        """The tries counted for the event so far."""
        with self._lock:
            return self._attempts.get(key, 0)

    def set_attempts(self, key: Key, n: int) -> None:
        with self._lock:
            self._attempts[key] = n

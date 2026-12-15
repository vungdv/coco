"""The journal: the consumer of the `journal` queue that keeps one row per outcome (ADR-0021 "Journal").

It runs on the Order Assistant's thread, after each input and at start. A row has the outcome without its `result`
(which may hold names), and the `audit` view lists the rows that are not `done`. A row is written once per key, so a
crash between the write and the ack only makes the next drain write it again to no effect.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Protocol

from zalo_order_assistant.contracts.outcome import Reported, from_event
from zalo_order_assistant.contracts.queues import JOURNAL
from zalo_order_assistant.intake_queue import EventQueue

log = logging.getLogger(__name__)


class JournalStore(Protocol):
    def add(self, reported: Reported, recorded_at: float) -> bool:
        """Keep the outcome. False when the input's (channel, key) already has a row: nothing changes."""
        ...


class Journal:
    def __init__(self, queue: EventQueue, store: JournalStore, *, clock: Callable[[], float] = time.time) -> None:
        self._queue, self._clock = queue, clock
        self.store = store

    def drain(self) -> int:
        """Write every outcome that waits. Returns how many events were handled."""
        n = 0
        while (delivery := self._queue.dequeue([JOURNAL])) is not None:
            try:
                self.store.add(from_event(delivery.event), self._clock())
            except ValueError:  # not an outcome: nothing to keep, and it must not hold the queue
                log.error("journal_event_invalid id=%s", delivery.event.id)
            self._queue.ack(delivery)
            n += 1
        return n

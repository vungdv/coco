"""The in-memory event queue, for tests: the same rules as the SQLite queue, kept in a list (ADR-0021). It passes the
same contract suite. Production code never imports it: a restart would lose every input."""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass

from assistant.intake_queue._event import CloudEvent
from assistant.intake_queue._port import StateError


@dataclass
class _Row:
    seq: int
    queue: str
    event: CloudEvent
    inflight: bool = False


class InMemoryEventQueue:
    def __init__(self) -> None:
        self._rows: list[_Row] = []
        self._seq = 0
        self._out: dict[int, tuple[CloudEvent, _Row]] = {}  # in flight, by object identity, with the row
        self._cond = threading.Condition()

    def publish(self, queue: str, event: CloudEvent) -> None:
        with self._cond:
            self._seq += 1
            self._rows.append(_Row(self._seq, queue, copy.deepcopy(event)))
            self._cond.notify_all()

    def consume(self, queues: Sequence[str], *, wait: float = 0) -> CloudEvent | None:
        deadline = time.monotonic() + wait
        with self._cond:
            while True:
                for q in queues:
                    head = next((r for r in self._rows if r.queue == q), None)
                    if head is None:
                        continue
                    if head.inflight:
                        break  # an earlier queue's event is being handled: later queues wait
                    head.inflight = True
                    event = copy.deepcopy(head.event)
                    self._out[id(event)] = (event, head)  # the event stays in the map, so its id is not reused
                    return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)

    def _held(self, event: CloudEvent) -> _Row:
        if (held := self._out.pop(id(event), None)) is None:
            raise StateError(f"event {event.id} is not in flight under this object")
        return held[1]

    def ack(self, event: CloudEvent) -> None:
        with self._cond:
            self._rows.remove(self._held(event))
            self._cond.notify_all()

    def nack(self, event: CloudEvent, *, requeue: bool = True) -> None:
        with self._cond:
            row = self._held(event)
            if requeue:
                row.inflight = False
            else:
                self._rows.remove(row)
            self._cond.notify_all()

    def shutdown(self) -> None:
        pass

    # --- not part of the port: for the composition root (status, back-pressure) and for tests --------------------

    def depth(self, queue: str) -> int:
        """Events of `queue` that are ready or in flight."""
        with self._cond:
            return sum(1 for r in self._rows if r.queue == queue)

    def events(self, queue: str) -> list[CloudEvent]:
        """What `queue` holds, oldest first, in flight or not."""
        with self._cond:
            return [r.event for r in self._rows if r.queue == queue]

    def restart(self) -> int:
        """A restart of the process: what was in flight is ready again, as the SQLite queue does at open."""
        with self._cond:
            cut = [r for r in self._rows if r.inflight]
            for r in cut:
                r.inflight = False
            self._out.clear()
            self._cond.notify_all()
            return len(cut)

    def inflight(self, queue: str) -> bool:
        with self._cond:
            return any(r.inflight for r in self._rows if r.queue == queue)

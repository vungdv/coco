"""The in-memory event queue, for tests: the same rules as the SQLite queue, kept in a list (ADR-0021). It passes the
same contract suite. Production code never imports it: a restart would lose every input."""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from zalo_order_assistant.intake_queue._event import CloudEvent
from zalo_order_assistant.intake_queue._port import RETENTION_DAYS, Delivery, Head, StateError, pick


@dataclass
class _Row:
    seq: int
    queue: str
    event: CloudEvent
    state: str = "ready"  # ready | inflight | done
    attempts: int = 0
    cut_off: bool = False
    receipt: int = 0
    not_before: float = 0.0
    checkpoint: Any = None
    done_at: float | None = None


@dataclass(frozen=True)
class Peek:
    """What a test may look at on one stored event, without dequeuing it."""

    state: str  # ready | inflight | done
    attempts: int
    cut_off: bool
    checkpoint: Any
    not_before: float
    event: CloudEvent


class InMemoryEventQueue:
    def __init__(
        self, *, retention_seconds: float = RETENTION_DAYS * 86400, clock: Callable[[], float] = time.time
    ) -> None:
        self._clock, self._retention = clock, retention_seconds
        self._rows: list[_Row] = []
        self._index: dict[tuple[str, str, str], _Row] = {}  # (queue, source, id): the key
        self._seq = 0
        self._cond = threading.Condition()

    def _find(self, queue: str, event: CloudEvent) -> _Row | None:
        return self._index.get((queue, event.source, event.id))

    def _insert(self, queue: str, event: CloudEvent, *, done_at: float | None = None) -> bool:
        if self._find(queue, event) is not None:
            return False
        self._seq += 1
        done = done_at is not None
        stored = replace(event, data=None) if done else copy.deepcopy(event)
        row = _Row(self._seq, queue, stored, "done" if done else "ready", done_at=done_at)
        self._rows.append(row)
        self._index[(queue, event.source, event.id)] = row
        return True

    def _held(self, d: Delivery) -> _Row:
        row = self._find(d.queue, d.event)
        if row is None or row.state != "inflight" or row.receipt != d.receipt:
            raise StateError(f"event {d.queue} {d.event.id} is not in flight under this delivery")
        return row

    def _purge(self) -> None:
        cutoff = self._clock() - self._retention
        old = [r for r in self._rows if r.state == "done" and (r.done_at or 0) < cutoff]
        if old:
            self._rows = [r for r in self._rows if r not in old]
            for r in old:
                del self._index[(r.queue, r.event.source, r.event.id)]

    def enqueue(self, queue: str, event: CloudEvent) -> bool:
        with self._cond:
            stored = self._insert(queue, event)
            self._cond.notify_all()
            return stored

    def dequeue(self, queues: Sequence[str], *, wait: float = 0) -> Delivery | None:
        deadline = time.monotonic() + wait
        with self._cond:
            while True:
                heads = []
                for q in queues:
                    first = next((r for r in self._rows if r.queue == q and r.state != "done"), None)
                    heads.append(Head(first.seq, first.state == "ready", first.not_before) if first else None)
                seq, due_in = pick(heads, self._clock())
                if seq is not None:
                    row = next(r for r in self._rows if r.seq == seq)
                    d = Delivery(
                        row.queue,
                        copy.deepcopy(row.event),
                        row.attempts,
                        row.cut_off,
                        copy.deepcopy(row.checkpoint),
                        row.receipt + 1,
                    )
                    row.state, row.receipt, row.cut_off = "inflight", d.receipt, False
                    return d
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining if due_in is None else min(remaining, due_in))

    def checkpoint(self, delivery: Delivery, state: Any) -> None:
        with self._cond:
            self._held(delivery).checkpoint = copy.deepcopy(state)

    def ack(self, delivery: Delivery, *, publish: Sequence[tuple[str, CloudEvent]] = ()) -> None:
        with self._cond:
            row = self._held(delivery)
            before = (row.state, row.checkpoint, row.done_at, row.event, len(self._rows), self._seq)
            try:  # one transaction: all of it, or none
                row.state, row.checkpoint, row.done_at = "done", None, self._clock()
                row.event = replace(row.event, data=None)
                for queue, event in publish:
                    self._insert(queue, event)
            except BaseException:
                row.state, row.checkpoint, row.done_at, row.event, kept, self._seq = before
                for added in self._rows[kept:]:
                    del self._index[(added.queue, added.event.source, added.event.id)]
                del self._rows[kept:]
                raise
            self._purge()
            self._cond.notify_all()

    def nack(self, delivery: Delivery, *, delay: float = 0, count_attempt: bool = True) -> None:
        with self._cond:
            row = self._held(delivery)
            row.state = "ready"
            row.attempts += 1 if count_attempt else 0
            row.not_before = self._clock() + max(delay, 0.0)
            self._cond.notify_all()

    def depth(self, queue: str) -> int:
        with self._cond:
            return sum(1 for r in self._rows if r.queue == queue and r.state != "done")

    def recover(self) -> int:
        with self._cond:
            cut = [r for r in self._rows if r.state == "inflight"]
            for r in cut:
                r.state, r.attempts, r.cut_off, r.not_before = "ready", r.attempts + 1, True, 0.0
            self._purge()
            self._cond.notify_all()
            return len(cut)

    def import_done(self, items: Iterable[tuple[str, CloudEvent, float]]) -> int:
        cutoff = self._clock() - self._retention
        with self._cond:
            return sum(self._insert(queue, event, done_at=at) for queue, event, at in items if at >= cutoff)

    def shutdown(self) -> None:
        pass

    # --- for tests only: look without taking ----------------------------------------------------------------------

    def peek(self, queue: str, id: str) -> Peek | None:
        """The first event of `queue` with this id, in any state."""
        with self._cond:
            row = next((r for r in self._rows if r.queue == queue and r.event.id == id), None)
            if row is None:
                return None
            return Peek(row.state, row.attempts, row.cut_off, copy.deepcopy(row.checkpoint), row.not_before, row.event)

    def due_in(self, queue: str) -> float | None:
        """Seconds until the head of `queue` is due; None when it is empty or its head is in flight."""
        with self._cond:
            head = next((r for r in self._rows if r.queue == queue and r.state != "done"), None)
            if head is None or head.state != "ready":
                return None
            return max(head.not_before - self._clock(), 0.0)

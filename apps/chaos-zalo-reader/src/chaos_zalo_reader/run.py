"""Runs one scenario and judges it. After the hostile messages comes a harmless one, which the Assistant only skips.
The pipeline survived when the inbox empties. When it does not, the chaos takes its own messages out again, so that
real orders do not wait behind them."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from chaos_zalo_reader.queue import Taken
from chaos_zalo_reader.scenarios import MARK, Body, Scenario, event, put

# How long to try to clean up. The Assistant can hold a message it cannot read for its whole lease of 2 minutes, and
# take it again before the chaos does.
CLEAN_SECONDS = 600.0


class Queue(Protocol):
    def publish(self, body: Body) -> int: ...
    def depth(self) -> int: ...
    def take(self) -> Taken | None: ...
    def remove(self, taken: Taken) -> None: ...
    def give_back(self, taken: Taken) -> None: ...


class NotClean(RuntimeError):
    """Messages of the chaos may still be in the queue."""


@dataclass(frozen=True)
class Result:
    broken: str | None  # what broke, or None when the pipeline survived
    statuses: dict[int, int]  # how often the queue answered each status
    seconds: float


class Runner:
    def __init__(
        self,
        queue: Queue,
        limit: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._queue, self._limit, self._clock, self._sleep = queue, limit, clock, sleep

    def run(self, scenario: Scenario) -> Result:
        started = self._clock()
        statuses = Counter(self._queue.publish(body) for body in scenario.bodies())
        problems = []
        if errors := sum(n for status, n in statuses.items() if status >= 500):
            # The reader takes a 5xx for an outage: it sends the same message again without end, and reads no chat.
            problems.append(f"READER STUCK: {errors} answered with 5xx, which the reader would send again forever")
        if any(status == 201 for status in statuses) and not self.passes():
            # A slow real order can look the same, so only what was found in the queue counts.
            if removed := self.clean():
                problems.append(f"QUEUE STUCK: orders would wait forever. Removed {removed} of its messages")
        return Result("; ".join(problems) or None, dict(statuses), self._clock() - started)

    def passes(self) -> bool:
        """Whether a harmless message gets through: the inbox empties, or at least keeps getting shorter."""
        self._queue.publish(put(event()))
        shortest, since = self._queue.depth(), self._clock()
        while shortest:
            if self._clock() - since >= self._limit:
                return False
            self._sleep(1)
            if (depth := self._queue.depth()) < shortest:
                shortest, since = depth, self._clock()
        return True

    def clean(self) -> int:
        """Remove the chaos's messages from the queue, and nothing else. How many it removed."""
        removed, end = 0, self._clock() + CLEAN_SECONDS
        while self._queue.depth():
            if self._clock() >= end:
                raise NotClean
            taken = self._queue.take()  # None while the Assistant holds the first event
            if taken is None:
                self._sleep(0.5)
            elif MARK in taken.id:
                self._queue.remove(taken)
                removed += 1
            else:  # a real message: it keeps its place, and the Assistant gets time to take it
                self._queue.give_back(taken)
                self._sleep(3)
        return removed

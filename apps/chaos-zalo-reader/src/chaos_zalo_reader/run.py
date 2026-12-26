"""Runs one scenario and judges it. After the hostile messages comes one normal order, from another customer. The
pipeline survived when that order still reaches the order book: a message may fail, but it must not harm the next."""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from chaos_zalo_reader.scenarios import Body, Scenario, order_event, put

NORMAL_PORTIONS = 2  # what `order_event` orders


class Pipeline(Protocol):
    def publish(self, body: Body) -> int: ...
    def waiting(self) -> int: ...
    def empty(self) -> None: ...
    def portions(self, customer: str) -> int: ...


@dataclass(frozen=True)
class Result:
    broken: str | None  # what broke, or None when the pipeline survived
    statuses: dict[int, int]  # how often the queue answered each status
    seconds: float


def _drained(pipeline: Pipeline, limit: float, clock: Callable[[], float], sleep: Callable[[float], None]) -> bool:
    end = clock() + limit
    while pipeline.waiting():
        if clock() >= end:
            return False
        sleep(1)
    return True


def run(
    scenario: Scenario,
    pipeline: Pipeline,
    limit: float,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Result:
    started = clock()
    hostile, normal = f"chaos-{uuid.uuid4().hex}", f"chaos-{uuid.uuid4().hex}"
    statuses = Counter(pipeline.publish(body) for body in scenario.bodies(hostile))
    problems = []
    if any(status >= 500 for status in statuses):
        # The reader takes a 5xx for an outage: it sends the same message again without end, and reads no chat.
        problems.append("READER STUCK: the queue answers 5xx, so the reader would try this message forever")
    pipeline.publish(put(order_event(normal)))
    if not _drained(pipeline, limit, clock, sleep):
        problems.append(f"QUEUE STUCK: {pipeline.waiting()} still waiting after {limit:.0f} s")
        pipeline.empty()  # so the next scenario starts clean
    else:
        if (got := pipeline.portions(normal)) != NORMAL_PORTIONS:
            problems.append(f"ORDER LOST: the normal order after it has {got} portions, not {NORMAL_PORTIONS}")
        if scenario.portions is not None and (got := pipeline.portions(hostile)) != scenario.portions:
            problems.append(f"WRONG ORDER: {got} portions, not {scenario.portions}")
    return Result("; ".join(problems) or None, dict(statuses), clock() - started)

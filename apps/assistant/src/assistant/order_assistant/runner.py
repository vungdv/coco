"""Runs the Order Assistant on the calling thread, one turn after another (order-intake 2.design.md "One thread and
stop", ADR-0028).

It is the only consumer of the queue. A turn shows the reader states that wait, repeats the status, and tries one
inbox event: it hands the event to the worker, and ends it with an `ack` or a `nack` as the worker says. An idle turn
waits in `consume` for an event, so no channel wakes it. A fatal reader state stops only the reader, never this run
(ADR-0027). A stop is heard between turns and ends a wait early; a try in progress finishes first.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable

from assistant.contracts.queues import READER_STATE
from assistant.contracts.reader_state import to_state
from assistant.events import ReaderState
from assistant.intake_queue import CloudEvent, EventQueue, QueueUnreachable, StateError
from assistant.order_assistant.intent import Status
from assistant.order_assistant.worker import Dropped, OrderAssistant, Retry
from assistant.shared.retry import RetryPolicy
from assistant.shared.trace_context import trace_id

log = logging.getLogger(__name__)

STATES_PER_TURN = 10  # more than arrive during one slow try; a day's backlog still does not hold the orders up


class Runner:
    def __init__(
        self,
        event_queue: EventQueue,
        assistant: OrderAssistant,
        *,
        statuses: Iterable[Status] = (),
        on_reader: Callable[[ReaderState], None] = lambda _: None,
        tick_seconds: float = 1.0,
        reader_fresh_seconds: float = 180.0,
        now: Callable[[], float] = time.time,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.queue, self.assistant = event_queue, assistant
        self.statuses, self._on_reader = tuple(statuses), on_reader
        self.tick_seconds, self.reader_fresh_seconds = tick_seconds, reader_fresh_seconds
        self._now, self._sleep = now, sleep or self._wait
        self.outage_policy = RetryPolicy()  # the wait while the queue is unreachable: 2 s doubling, at most 60 s
        self._outages = 0  # turns in a row that the queue was unreachable
        self._stopping = False

    def stop(self) -> None:
        """Ask `run` to return: within a tick, or after the try in progress. Safe from a signal handler."""
        self._stopping = True

    def run(self) -> None:
        """Take turns until `stop()`. An error that escapes a try is raised: an unclean exit, so its event stays in
        flight and is delivered again when its lease ends."""
        clean = False
        try:
            while not self._stopping:
                self.turn()
            clean = True
        finally:
            log.info("order_assistant_stopped clean=%s", clean)

    def turn(self) -> None:
        """Show the reader states that wait, repeat the status, and try one event.

        An unreachable queue is waited out, not fatal: the next turn asks again. A call lost on the way is safe to
        repeat, as an event that was taken is ready again when its lease ends. A bad key still raises."""
        try:
            behind = all(self.watch() for _ in range(STATES_PER_TURN))
            if not behind:  # while older states wait, the newest is not known: "not running" could be wrong
                for status in self.statuses:
                    status.tick()
            if not self._stopping:
                self.step(wait=0 if behind else self.tick_seconds)
        except QueueUnreachable as e:
            self._outages += 1
            delay = self.outage_policy.delay(self._outages)
            log.warning("queue_unreachable failures=%d retry_in=%.0fs error=%s", self._outages, delay, e)
            self._sleep(delay)
            return
        if self._outages:
            log.info("queue_reachable after_failures=%d", self._outages)
            self._outages = 0

    def watch(self) -> bool:
        """Take one reader state that waits, show it if it is recent, and ack it. False when none waits. A state that
        is not one is logged and acked."""
        d = self.queue.consume([READER_STATE])
        if d is None:
            return False
        try:
            state = to_state(d)
        except ValueError:
            log.error("reader_state_refused id=%s trace_id=%s", d.id, trace_id(d.traceparent))
        else:
            if self._age(d) <= self.reader_fresh_seconds:  # an older one says nothing about now
                self._on_reader(state)
        self.queue.ack(d)
        return True

    def step(self, wait: float = 0) -> bool:
        """Write the outcomes that wait, then take the event that is due, waiting up to `wait` seconds for one, and try
        it once. False when none is due."""
        self.assistant.journal.drain()
        d = self.queue.consume(self.assistant.queues, wait=wait)
        if d is None:
            return False
        result = self.assistant.process(d)
        try:
            if isinstance(result, Retry):
                self._sleep(result.delay)  # the retry policy's backoff: the event stays in flight meanwhile
                self.queue.nack(d, requeue=True)
            elif isinstance(result, Dropped):
                self.queue.ack(d)
            else:
                for queue, event in result.publish:  # before the ack: a crash between the two sends the outcome twice
                    self.queue.publish(queue, event)
                self.queue.ack(d)
                self.assistant.forget(result)
        except StateError:  # no longer ours: its lease ended during the try, and it was handed out again
            log.error("event_ack_refused type=%s key=%s trace_id=%s", d.type, d.id, trace_id(d.traceparent))
        self.assistant.journal.drain()
        return True

    def _age(self, d: CloudEvent) -> float:
        return self._now() - d.time.timestamp() if d.time else float("inf")

    def _wait(self, seconds: float) -> None:
        """Sleep in ticks, so that a stop ends the wait."""
        end = time.monotonic() + seconds
        while not self._stopping and (left := end - time.monotonic()) > 0:
            time.sleep(min(left, self.tick_seconds))

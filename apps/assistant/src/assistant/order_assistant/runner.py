"""Runs the Order Assistant on the calling thread, one turn after another (order-intake 2.design.md "One thread and
stop", ADR-0028).

It is the only consumer of the queue. A turn tries one inbox event: it hands the event to the worker, and ends it with
an `ack` or a `nack` as the worker says. An idle turn waits in `consume` for an event, so no channel wakes it. It knows
nothing of the apps that publish the events (ADR-0029). A stop is heard between turns and ends a wait early; a try in
progress finishes first.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from assistant.contracts.queues import inbox
from assistant.intake_queue import EventQueue, QueueUnreachable, StateError
from assistant.order_assistant.worker import Dropped, OrderAssistant, Retry
from assistant.shared.retry import RetryPolicy
from assistant.shared.trace_context import trace_id

log = logging.getLogger(__name__)


class Runner:
    def __init__(
        self,
        event_queue: EventQueue,
        assistant: OrderAssistant,
        *,
        tick_seconds: float = 1.0,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.queue, self.assistant = event_queue, assistant
        self.tick_seconds = tick_seconds
        self._sleep = sleep or self._wait
        # the inbox of each intent, in priority order; a channel with no intent keeps its inbox untouched
        self._queues = [inbox(i.name) for i in assistant.intents.values()]
        self.outage_policy = RetryPolicy()  # the wait while the queue is unreachable: 2 s doubling, at most 60 s
        self._outages = 0  # turns in a row that the queue was unreachable
        self._stopping = False
        self._running = False
        self._last_beat = time.monotonic()

    # --- for the health check, which asks from another thread (ADR-0033) ----------------------------------------------

    @property
    def taking_events(self) -> bool:
        return self._running and not self._stopping

    def silent_seconds(self) -> float:
        """Since the loop last made progress. A wait is progress: an idle or held queue is not a hang."""
        return time.monotonic() - self._last_beat

    def _beat(self) -> None:
        self._last_beat = time.monotonic()

    # --- the loop -----------------------------------------------------------------------------------------------------

    def stop(self) -> None:
        """Ask `run` to return: within a tick, or after the try in progress. Safe from a signal handler."""
        self._stopping = True

    def run(self) -> None:
        """Take turns until `stop()`. An error that escapes a try is raised: an unclean exit, so its event stays in
        flight and is delivered again when its lease ends."""
        clean = False
        self._running = True
        try:
            while not self._stopping:
                self.turn()
            clean = True
        finally:
            self._running = False
            log.info("order_assistant_stopped clean=%s", clean)

    def turn(self) -> None:
        """Try one event.

        An unreachable queue is waited out, not fatal: the next turn asks again. A call lost on the way is safe to
        repeat, as an event that was taken is ready again when its lease ends. A bad key still raises."""
        self._beat()
        try:
            self.step(wait=self.tick_seconds)
        except QueueUnreachable as e:
            self._outages += 1
            delay = self.outage_policy.delay(self._outages)
            log.warning("queue_unreachable failures=%d retry_in=%.0fs error=%s", self._outages, delay, e)
            self._sleep(delay)
            return
        if self._outages:
            log.info("queue_reachable after_failures=%d", self._outages)
            self._outages = 0

    def step(self, wait: float = 0) -> bool:
        """Take the event that is due, waiting up to `wait` seconds for one, and try it once. False when none is due."""
        d = self.queue.consume(self._queues, wait=wait)
        if d is None:
            return False
        self._beat()
        result = self.assistant.process(d)
        self._beat()
        try:
            if isinstance(result, Retry):
                self._sleep(result.delay)  # the retry policy's backoff: the event stays in flight meanwhile
                self.queue.nack(d, requeue=True)
            elif isinstance(result, Dropped):
                self.queue.ack(d)
            else:
                for queue, event in result.publish:  # before the ack: a crash between the two sends the outcome twice
                    self.queue.publish(queue, event)
                    self._beat()
                self.queue.ack(d)
                self.assistant.forget(result)
        except StateError:  # no longer ours: its lease ended during the try, and it was handed out again
            log.error("event_ack_refused type=%s key=%s trace_id=%s", d.type, d.id, trace_id(d.traceparent))
        return True

    def _wait(self, seconds: float) -> None:
        """Sleep in ticks, so that a stop ends the wait."""
        end = time.monotonic() + seconds
        while not self._stopping and (left := end - time.monotonic()) > 0:
            self._beat()
            time.sleep(min(left, self.tick_seconds))

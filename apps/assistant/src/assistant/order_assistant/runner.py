"""Runs the Order Assistant: one thread tries events, the calling thread watches the reader's states and keeps the
status repeated (order-intake 2.design.md "Threads and stop").

It is the only consumer of the queue. Its worker thread waits in `consume` until an inbox event is due, so no channel
wakes it, hands the event to the worker, and ends it with an `ack` or a `nack` as the worker says. Its calling thread
consumes `reader.state`, the states the Zalo reader app repeats: it shows the newest one that is recent, and acks
older ones without acting on them. A fatal state stops only the reader, never this run (ADR-0027). That queue is read
on this thread so that a long try does not delay the stop. A stop lets the try in progress finish for
`stop_timeout_seconds`, then puts its event back with no try counted.
"""

from __future__ import annotations

import logging
import threading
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


class Runner:
    def __init__(
        self,
        event_queue: EventQueue,
        assistant: OrderAssistant,
        *,
        statuses: Iterable[Status] = (),
        on_reader: Callable[[ReaderState], None] = lambda _: None,
        tick_seconds: float = 1.0,
        stop_timeout_seconds: float = 5.0,
        reader_fresh_seconds: float = 180.0,
        now: Callable[[], float] = time.time,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.queue, self.assistant = event_queue, assistant
        self._current: CloudEvent | None = None
        self._released = False  # the current event was put back by a stop while its try still ran
        self._stop_event = threading.Event()
        self._sleep = sleep or (lambda seconds: self._stop_event.wait(seconds))  # a stop ends a retry wait early
        self.statuses, self._on_reader = tuple(statuses), on_reader
        self.tick_seconds, self.stop_timeout_seconds = tick_seconds, stop_timeout_seconds
        self.reader_fresh_seconds, self._now = reader_fresh_seconds, now
        self.outage_policy = (
            RetryPolicy()
        )  # the wait between asks while the queue is unreachable: 2 s doubling, at most 60 s
        self._outage = {"watch": 0, "work": 0}  # failures in a row, one count per thread
        self._stopping = False
        self._error: BaseException | None = None
        self.worker_thread: threading.Thread | None = None

    def stop(self) -> None:
        """Ask `run` to return, within a tick. Safe from any thread or a signal handler."""
        self._stopping = True
        self._stop_event.set()

    def run(self) -> None:
        """Try events until `stop()`. An error that escapes a try is raised here: an unclean exit, so its event stays
        `processing` and counts a try at the next start."""
        thread = self.worker_thread = threading.Thread(target=self._work, name="order-assistant", daemon=True)
        thread.start()
        try:
            while not self._stopping:
                if not self.watch(wait=self.tick_seconds):
                    for status in self.statuses:
                        status.tick()
        finally:
            self._stopping = True
            thread.join(self.stop_timeout_seconds)
            in_flight = thread.is_alive()
            if in_flight:
                self._release_current()
            log.info("order_assistant_stopped in_flight=%s clean=%s", in_flight, self._error is None)
            if self._error is not None:
                raise self._error

    def watch(self, wait: float = 0) -> bool:
        """Take the reader state that waits, waiting up to `wait` seconds for one, show it if it is recent, and ack it.
        False when none waits. A state that is not one is logged and acked."""
        d = self._consume([READER_STATE], wait, "watch")
        if d is None:
            return False
        try:
            state = to_state(d)
        except ValueError:
            log.error("reader_state_refused id=%s trace_id=%s", d.id, trace_id(d.traceparent))
            self.queue.ack(d)
            return True
        if self._age(d) <= self.reader_fresh_seconds:  # a state from before this start says nothing about now
            self._on_reader(state)
        self.queue.ack(d)
        return True

    def _consume(self, queues: Iterable[str], wait: float, thread: str) -> CloudEvent | None:
        """`queue.consume`, except that an unreachable queue is waited out, not fatal: it logs, waits as the policy says
        (a stop ends the wait) and returns None, so the caller asks again. A consume lost on the way is safe to repeat:
        an event it took is ready again when its lease ends. A bad key still raises, and stops the run."""
        try:
            d = self.queue.consume(list(queues), wait=wait)
        except QueueUnreachable as e:
            self._outage[thread] += 1
            delay = self.outage_policy.delay(self._outage[thread])
            log.warning(
                "queue_unreachable thread=%s failures=%d retry_in=%.0fs error=%s",
                thread,
                self._outage[thread],
                delay,
                e,
            )
            self._stop_event.wait(delay)
            return None
        if self._outage[thread]:
            log.info("queue_reachable thread=%s after_failures=%d", thread, self._outage[thread])
            self._outage[thread] = 0
        return d

    def _age(self, d: CloudEvent) -> float:
        return self._now() - d.time.timestamp() if d.time else float("inf")

    def _work(self) -> None:
        try:
            while not self._stopping:
                self.step(wait=self.tick_seconds)
        except BaseException as error:  # handed to `run`, which raises it on the main thread
            if self._stopping:  # a try left behind by a stop: its event is already back in the queue
                log.error("order_assistant_error_after_stop error_type=%s", type(error).__name__)
                return
            self._error = error
            self.stop()

    def step(self, wait: float = 0) -> bool:
        """Write the outcomes that wait, then take the event that is due, waiting up to `wait` seconds for one, and try
        it once. False when none is due."""
        self.assistant.journal.drain()
        d = self._consume(self.assistant.queues, wait, "work")
        if d is None:
            return False
        self._current, self._released = d, False
        try:
            result = self.assistant.process(d)
            if isinstance(result, Retry):
                self._sleep(result.delay)  # the retry policy's backoff: the event stays in flight meanwhile
                self._still_ours(d)
                self.queue.nack(d, requeue=True)
            elif isinstance(result, Dropped):
                self._still_ours(d)
                self.queue.ack(d)
            else:
                self._still_ours(d)
                for queue, event in result.publish:  # before the ack: a crash between the two sends the outcome twice
                    self.queue.publish(queue, event)
                self.queue.ack(d)
                self.assistant.forget(result)
        except StateError:  # no longer ours: put back by a stop while this try was still running
            log.error("event_ack_refused type=%s key=%s trace_id=%s", d.type, d.id, trace_id(d.traceparent))
        finally:
            self._current = None
        self.assistant.journal.drain()
        return True

    def _still_ours(self, d: CloudEvent) -> None:
        if self._released:
            raise StateError(f"event {d.type} {d.id} was put back by a stop")

    def _release_current(self) -> None:
        """Put the event being tried back, when a stop cannot wait for it (order-intake 1.3). Its late result is then
        refused."""
        d = self._current
        if d is None:
            return
        self._released = True
        self.assistant.release(d)
        try:
            self.queue.nack(d, requeue=True)
            log.info("stopped_mid_event type=%s key=%s", d.type, d.id)
        except StateError:
            pass  # it was acked meanwhile

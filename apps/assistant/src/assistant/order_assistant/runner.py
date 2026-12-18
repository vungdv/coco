"""Runs the Order Assistant: one thread tries events, the calling thread watches the reader's states and keeps the
status repeated (order-intake 2.design.md "Threads and stop").

It is the only consumer of the queue. Its worker thread waits in `consume` until an inbox event is due, so no channel
wakes it, hands the event to the worker, and ends it with an `ack` or a `nack` as the worker says. Its calling thread
consumes `reader.state`, the Zalo reader's states: it shows each and, when the reader gave up, stops. That queue is
read on this thread so that a long try does not delay the stop. A stop lets the try in progress finish for
`stop_timeout_seconds`, then puts its event back with no try counted.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable

from assistant.contracts.queues import READER_STATE
from assistant.contracts.reader_state import to_state
from assistant.events import ReaderState
from assistant.intake_queue import CloudEvent, EventQueue, StateError
from assistant.order_assistant.intent import Status
from assistant.order_assistant.worker import Dropped, OrderAssistant, Retry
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
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.queue, self.assistant = event_queue, assistant
        self._current: CloudEvent | None = None
        self._released = False  # the current event was put back by a stop while its try still ran
        self._stop_event = threading.Event()
        self._sleep = sleep or (lambda seconds: self._stop_event.wait(seconds))  # a stop ends a retry wait early
        self.statuses, self._on_reader = tuple(statuses), on_reader
        self.tick_seconds, self.stop_timeout_seconds = tick_seconds, stop_timeout_seconds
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
        """Take the reader state that waits, waiting up to `wait` seconds for one, show it and ack it; a fatal one
        stops the run. False when none waits. A state that is not one is logged and acked."""
        d = self.queue.consume([READER_STATE], wait=wait)
        if d is None:
            return False
        try:
            state = to_state(d)
        except ValueError:
            log.error("reader_state_refused id=%s trace_id=%s", d.id, trace_id(d.traceparent))
            self.queue.ack(d)
            return True
        self._on_reader(state)
        self.queue.ack(d)
        if state.fatal:
            log.error("reader_gave_up state=%s: stopping", state.state.value)
            self.stop()
        return True

    def drop_stale_states(self) -> None:
        """Ack the reader states an earlier run left: they say nothing about this one, and a fatal one would stop it at
        once. Call it before the reader starts."""
        dropped = 0
        while (d := self.queue.consume([READER_STATE])) is not None:
            self.queue.ack(d)
            dropped += 1
        if dropped:
            log.info("reader_states_dropped count=%d", dropped)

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
        d = self.queue.consume(self.assistant.queues, wait=wait)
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

"""Runs the Order Assistant: one thread tries events, the calling thread watches for a stop and keeps the status
repeated (order-intake 2.design.md "Threads and stop").

It is the inboxes' consumer and the only caller of the queue: its thread waits in `dequeue` until an event is due, so no
channel wakes it, hands the event to the worker, and ends it with an `ack` or a `nack` as the worker says. The Zalo
channel passes the reader's states on (`notify`). A stop lets the try in progress finish for `stop_timeout_seconds`,
then puts its event back with no try counted.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Iterable

from assistant.events import Event, ReaderState
from assistant.intake_queue import Delivery, EventQueue, StateError
from assistant.order_assistant.intent import Status
from assistant.order_assistant.worker import OrderAssistant, Retry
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
    ) -> None:
        self.queue, self.assistant = event_queue, assistant
        self._current: Delivery | None = None
        self.statuses, self._on_reader = tuple(statuses), on_reader
        self.tick_seconds, self.stop_timeout_seconds = tick_seconds, stop_timeout_seconds
        self._control: queue.SimpleQueue[None] = queue.SimpleQueue()  # reentrant: a signal handler may put
        self._stopping = False
        self._error: BaseException | None = None
        self.worker_thread: threading.Thread | None = None

    def notify(self, event: Event) -> None:
        """Safe from any thread; never handles an event inline."""
        if isinstance(event, ReaderState):
            self._on_reader(event)
            if event.fatal:
                log.error("reader_gave_up state=%s: stopping", event.state.value)
                self.stop()

    def stop(self) -> None:
        """Ask `run` to return. Safe from any thread or a signal handler."""
        self._stopping = True
        self._control.put(None)

    def run(self) -> None:
        """Try events until `stop()`. An error that escapes a try is raised here: an unclean exit, so its event stays
        `processing` and counts a try at the next start."""
        thread = self.worker_thread = threading.Thread(target=self._work, name="order-assistant", daemon=True)
        thread.start()
        try:
            while True:
                try:
                    self._control.get(timeout=self.tick_seconds)
                    break
                except queue.Empty:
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
        d = self.queue.dequeue(self.assistant.queues, wait=wait)
        if d is None:
            return False
        self._current = d
        try:
            result = self.assistant.process(d)
            if isinstance(result, Retry):
                self.queue.nack(d, delay=result.delay, count_attempt=result.count_attempt)
            else:
                self.queue.ack(d, publish=result.publish)
                self.assistant.forget(result)
        except StateError:  # no longer ours: put back by a stop while this try was still running
            log.error(
                "event_ack_refused queue=%s key=%s trace_id=%s", d.queue, d.event.id, trace_id(d.event.traceparent)
            )
        finally:
            self._current = None
        self.assistant.journal.drain()
        return True

    def _release_current(self) -> None:
        """Put the event being tried back with no try counted, when a stop cannot wait for it (order-intake 1.3). Its
        late result is then refused by the queue."""
        d = self._current
        if d is None:
            return
        self.assistant.release(d)
        try:
            self.queue.nack(d, delay=0, count_attempt=False)
            log.info("stopped_mid_event queue=%s key=%s", d.queue, d.event.id)
        except StateError:
            pass  # it was acked meanwhile

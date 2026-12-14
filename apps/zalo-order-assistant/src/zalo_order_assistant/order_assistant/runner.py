"""Runs the Order Assistant: one thread tries events, the calling thread watches for a stop and keeps the status
repeated (order-intake 2.design.md "Threads and stop").

It is the channels' consumer: a channel says an event is waiting (`wake`), and the Zalo channel passes the reader's
states on (`notify`). A stop lets the try in progress finish for `stop_timeout_seconds`, then puts its event back with
no try counted.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Iterable

from zalo_order_assistant.events import Event, ReaderState
from zalo_order_assistant.order_assistant.intent import Status
from zalo_order_assistant.order_assistant.worker import OrderAssistant

log = logging.getLogger(__name__)


class Runner:
    def __init__(
        self,
        assistant: OrderAssistant,
        *,
        statuses: Iterable[Status] = (),
        on_reader: Callable[[ReaderState], None] = lambda _: None,
        tick_seconds: float = 1.0,
        stop_timeout_seconds: float = 5.0,
    ) -> None:
        self.assistant = assistant
        self.statuses, self._on_reader = tuple(statuses), on_reader
        self.tick_seconds, self.stop_timeout_seconds = tick_seconds, stop_timeout_seconds
        self._control: queue.SimpleQueue[None] = queue.SimpleQueue()  # reentrant: a signal handler may put
        self._wake = threading.Event()
        self._stopping = False
        self._error: BaseException | None = None
        self.worker_thread: threading.Thread | None = None

    def wake(self) -> None:
        self._wake.set()

    def notify(self, event: Event) -> None:
        """Safe from any thread; never handles an event inline."""
        if isinstance(event, ReaderState):
            self._on_reader(event)
            if event.fatal:
                log.error("reader_gave_up state=%s: stopping", event.state.value)
                self.stop()
        self.wake()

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
            self._wake.set()
            thread.join(self.stop_timeout_seconds)
            in_flight = thread.is_alive()
            if in_flight:
                self.assistant.release_current()
            log.info("order_assistant_stopped in_flight=%s clean=%s", in_flight, self._error is None)
            if self._error is not None:
                raise self._error

    def _work(self) -> None:
        try:
            while not self._stopping:
                self._wake.clear()
                if self._stopping:
                    break
                if self.assistant.step():
                    continue
                due = self.assistant.due_in()
                self._wake.wait(self.tick_seconds if due is None else min(self.tick_seconds, due))
        except BaseException as error:  # handed to `run`, which raises it on the main thread
            if self._stopping:  # a try left behind by a stop: its event is already back in the queue
                log.error("order_assistant_error_after_stop error_type=%s", type(error).__name__)
                return
            self._error = error
            self.stop()

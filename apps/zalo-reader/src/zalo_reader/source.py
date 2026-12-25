"""ZaloReader: polls Zalo Web on its own thread and publishes to the event queue, the one thing it talks to.

Publishes each new text message once per run to `inbox.zalo`, and nothing else: a message that cannot be a valid
event is logged as `message_unreadable` and never published. Logs its state on every change and again every
`state_repeat_seconds` (preorder 8.2). Gives up, with a fatal state, only when the browser cannot be relaunched;
`finished` is then set and the app exits (preorder 8.5). It never reads from the queue.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Protocol

from opentelemetry.trace import SpanKind

from zalo_reader.adapter import PollResult
from zalo_reader.browser import BrowserError, Driver
from zalo_reader.channel_numbers import NO_NUMBERS, ChannelNumbers
from zalo_reader.events import IgnoredMessage, IgnoredReason, Message, ReaderStatus
from zalo_reader.ports import EventQueue, PublishAborted
from zalo_reader.telemetry import NOOP, Telemetry
from zalo_reader.trace_context import current_traceparent, trace_id
from zalo_reader.wire import INBOX, check_message, message_event

log = logging.getLogger(__name__)


class Poller(Protocol):
    def poll(self) -> PollResult: ...


class LoginPort(Protocol):
    """What the loop tells the login QR code's keeper (login.py)."""

    def on_login_page(self) -> None: ...
    def on_no_login_needed(self) -> None: ...
    def close(self) -> None: ...


class ZaloReader:
    def __init__(
        self,
        queue: EventQueue,
        poller: Poller,
        driver: Driver,
        *,
        poll_interval_seconds: float,
        state_repeat_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        login: LoginPort | None = None,
        telemetry: Telemetry = NOOP,
        numbers: ChannelNumbers = NO_NUMBERS,
    ) -> None:
        self._tel = telemetry
        self._numbers = numbers
        self._queue = queue
        self._poller = poller
        self._driver = driver
        self._login = login
        self.poll_interval = poll_interval_seconds
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._emitted: set[str] = set()
        self._ignored: set[str] = set()  # kept apart: a message ignored now may be readable, and published, later
        self._state: ReaderStatus | None = None
        self._state_repeat, self._clock = state_repeat_seconds, clock
        self._state_at = 0.0
        self.finished = threading.Event()  # set when the loop ends: a stop, or the reader gave up

    def start(self) -> None:
        self._stopping.clear()
        self._thread = threading.Thread(target=self._loop, name="zalo-reader", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=15)

    # --- loop -------------------------------------------------------------------------------------------------------

    def _loop(self) -> None:
        try:
            self._run_loop()
        except PublishAborted:  # a stop ended the wait for the queue: the event is read again at the next start
            log.info("reader_stopped_while_publishing")
        finally:
            self._close_login()
            self.finished.set()

    def _run_loop(self) -> None:
        try:
            self._open_browser()
            while not self._stopping.is_set():
                if not self.run_once():
                    return
                self._stopping.wait(self.poll_interval)
        except PublishAborted:
            raise
        except Exception as exc:  # never die silently: log the fatal state
            log.exception("reader_crashed error_type=%s", type(exc).__name__)
            self._numbers.polled(ReaderStatus.BROWSER_FAILED)
            self._log_state(ReaderStatus.BROWSER_FAILED, fatal=True)

    def _open_browser(self) -> None:
        try:
            self._driver.ensure_open()
        except BrowserError as exc:
            log.error("browser_open_failed error=%s", exc)

    def run_once(self) -> bool:
        """One poll. False when the Reader gave up (browser restarts exhausted)."""
        started = self._clock()
        result = self._poller.poll()
        attrs = {"state": result.state.value}
        self._tel.polls.add(1, attrs)
        self._tel.poll_duration.record(self._clock() - started, attrs)
        self._numbers.polled(result.state)
        self._report(result.state)
        self._keep_login_qr(result.state)
        if result.state is ReaderStatus.BROWSER_FAILED:
            if not self._driver.relaunch():
                self._log_state(ReaderStatus.BROWSER_FAILED, fatal=True)
                return False
            return True
        self._count_ignored(result.ignored)
        for m in result.messages:  # oldest first
            if m.key in self._emitted:
                continue
            self._emitted.add(m.key)  # an unreadable message too: it is logged once per run, not on every poll
            try:
                check_message(m)
            except ValueError as exc:
                log.warning("message_unreadable key=%s reason=%s", m.key, exc)
                self._numbers.ignored(IgnoredReason.UNREADABLE)
                continue
            self._publish_message(m)
        return True

    def _count_ignored(self, messages: list[IgnoredMessage]) -> None:
        """Once per message and run, however often it is seen. One that was published and then recalled in Zalo is not
        text any more, but it was passed on."""
        for m in messages:
            if m.key not in self._ignored and m.key not in self._emitted:
                self._ignored.add(m.key)
                self._numbers.ignored(m.reason)

    def _keep_login_qr(self, state: ReaderStatus) -> None:
        """While the login page shows, keep its QR code stored; once it does not, remove it (preorder story 10)."""
        if self._login is None or state is ReaderStatus.BROWSER_FAILED:
            return
        try:
            if state is ReaderStatus.LOGIN_REQUIRED:
                self._login.on_login_page()
            else:
                self._login.on_no_login_needed()
        except Exception as exc:  # the code is a help: reading must go on whatever it does
            log.warning("login_qr_failed error_type=%s", type(exc).__name__)

    def _close_login(self) -> None:
        if self._login is not None:
            try:
                self._login.close()
            except Exception as exc:
                log.warning("login_qr_failed error_type=%s", type(exc).__name__)

    def _report(self, state: ReaderStatus) -> None:
        now = self._clock()
        if state != self._state or now - self._state_at >= self._state_repeat:
            self._state, self._state_at = state, now
            self._log_state(state)

    def _publish_message(self, m: Message) -> None:
        with self._publish_span(INBOX) as traceparent:
            self._put(INBOX, message_event(m, traceparent))
            log.info("event_put id=%s trace_id=%s", m.key, trace_id(traceparent))

    def _log_state(self, state: ReaderStatus, *, fatal: bool = False) -> None:
        log.info("reader_state state=%s fatal=%s", state.value, fatal)

    @contextmanager
    def _publish_span(self, queue: str) -> Iterator[str]:
        """One trace per event: the event carries its `traceparent`, so the Assistant's work on it joins this trace."""
        attrs = {"messaging.system": "supabase", "messaging.destination.name": queue}
        with self._tel.tracer.start_as_current_span(
            f"publish {queue}", kind=SpanKind.PRODUCER, attributes={**attrs, "messaging.operation.type": "publish"}
        ):
            yield current_traceparent()

    def _put(self, queue: str, event: dict[str, Any]) -> None:
        attrs = {"messaging.destination.name": queue}
        started = self._clock()
        try:
            self._queue.publish(queue, event)
        except Exception as exc:
            attrs["error.type"] = type(exc).__name__
            raise
        finally:
            self._tel.published.add(1, attrs)
            self._tel.publish_duration.record(self._clock() - started, attrs)

"""Coordinator: the mediator, and the intake queue's one consumer (zalo-intake 2.design.md, order-intake 2.design.md).

Single-threaded and event-driven: `notify` only puts an event on the inbox, and one loop handles one event at a time.
The waiting messages live in the intake queue, not here: the Zalo channel puts them in and says `EventQueued`; the
Coordinator takes one at a time, oldest first, and settles each with its outcome. Commands to colleagues return at
once; their results come back as events. A retry releases the event to the queue with a delay and a timer posts
`RetryDue`, so the loop never sleeps.

Guarantees: one message at a time, oldest first; a message is settled only after its order is stored or after the
reason it produced none is known; the line is stored (`mark_sent`) before each send, so a retry re-sends it without
the model; per-message failures stop at the queue's attempt limit; systemic failures hold the queue, retry without
limit, count no attempt and are shown as the pipeline state. A clean stop releases the event in flight with no
attempt; an unclean exit leaves it `processing`, and the queue counts one attempt at the next start.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Collection
from typing import Protocol

from zalo_order_assistant.channels.zalo.event import CHANNEL, to_message
from zalo_order_assistant.events import (
    Event,
    EventQueued,
    ExtractFailed,
    FailureKind,
    Message,
    NotAnOrder,
    Order,
    OrderExtracted,
    OrderNotApplied,
    OrderPublished,
    PipelineState,
    PublishFailed,
    ReaderState,
    ReaderStatus,
    RetryDue,
)
from zalo_order_assistant.intake_queue.port import DEAD_LETTER, IntakeQueue, Outcome, Record, State
from zalo_order_assistant.order_line import order_from_line, order_to_line
from zalo_order_assistant.ports import Extractor, MessageSource, Publisher
from zalo_order_assistant.shared.trace_context import trace_id

log = logging.getLogger(__name__)


class Cancellable(Protocol):
    def cancel(self) -> None: ...


Scheduler = Callable[[float, Callable[[], None]], Cancellable]


def thread_timer(delay: float, fn: Callable[[], None]) -> Cancellable:
    t = threading.Timer(delay, fn)
    t.daemon = True
    t.start()
    return t


class _Stop:
    pass


_STOP = _Stop()

# Outcome statuses (order-intake 2.2, order-intake 2.design.md "Outcomes"). Every one but `done` is in the audit view.
DONE = "done"
SKIPPED = "skipped"
NOT_AN_ORDER = "not_an_order"
FAILED = "failed"
RETRY_CAP = DEAD_LETTER
NOT_APPLIED = "not_applied"  # a reduce/set/cancel/note the backend could not apply: no open order (spec v2 Z8)
INVALID_EVENT = "invalid event"


class Coordinator:
    def __init__(
        self,
        intake: IntakeQueue,
        *,
        include_own_messages: bool = False,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 60.0,
        repeat_state_seconds: float = 60.0,
        tick_seconds: float = 1.0,
        schedule: Scheduler = thread_timer,
        clock: Callable[[], float] = time.monotonic,
        on_status: Callable[[str], None] | None = None,
        skip_channels: Collection[str] = (),
    ) -> None:
        self._queue = intake
        self._skip_channels = tuple(
            skip_channels
        )  # channels with no consumer in this process (voice off): never in the way
        self.include_own_messages = include_own_messages
        self.base_backoff = base_backoff_seconds
        self.max_backoff = max_backoff_seconds
        self.repeat_state_seconds = repeat_state_seconds
        self.tick_seconds = tick_seconds
        self._schedule = schedule
        self._clock = clock
        self._on_status = on_status

        self._source: MessageSource | None = None
        self._extractor: Extractor | None = None
        self._publisher: Publisher | None = None

        self._inbox: queue.Queue[Event | _Stop] = queue.Queue()
        self._current: Record | None = None  # the event taken from the queue: extracting or publishing
        self._message: Message | None = None  # the current event as a Zalo message
        self._order: Order | None = None  # its order once extracted, or the line stored by an earlier attempt
        self._taken_at = 0.0
        self._timer: Cancellable | None = None
        self._systemic_failures = 0

        self.pipeline_state = PipelineState.OK
        self.reader_state: ReaderStatus | None = None
        self._state_logged_at = 0.0
        self.running = False
        self._closed = False  # stopped, or the reader gave up: nothing more is taken

    @property
    def max_attempts(self) -> int:
        return self._queue.max_attempts

    # --- wiring and lifecycle ---------------------------------------------------------------------------------------

    def attach(self, source: MessageSource, extractor: Extractor, publisher: Publisher) -> None:
        self._source, self._extractor, self._publisher = source, extractor, publisher

    def notify(self, event: Event) -> None:
        """Mediator entry point. Thread-safe; only enqueues, never runs a handler inline."""
        self._inbox.put(event)

    def run(self) -> None:
        """Start the Reader and handle events until `stop()` or a fatal Reader state."""
        assert self._source is not None, "attach() the colleagues first"
        self.running = True
        clean = False
        self._emit_status()
        self._source.start()
        try:
            self._pump()
            while self.running:
                try:
                    event = self._inbox.get(timeout=self.tick_seconds)
                except queue.Empty:
                    self._tick()
                    continue
                if isinstance(event, _Stop):
                    break
                self._dispatch(event)
                self._tick()
            clean = True
        finally:
            self.running = False
            self._closed = True
            self._cancel_timer()
            self._source.stop()
            in_flight = self._current is not None
            if clean and self._current is not None:  # a clean stop counts no attempt
                self._queue.release(self._current.channel, self._current.id, delay=0, count_attempt=False)
                self._current = None
            log.info("coordinator_stopped queued=%d in_flight=%s clean=%s", self.queued, in_flight, clean)

    def stop(self) -> None:
        """Ask the loop to stop. Safe from any thread or a signal handler. The event in flight goes back to the
        queue."""
        self._inbox.put(_STOP)

    def drain(self) -> int:
        """Handle every event already in the inbox without blocking (for tests and replay). Returns how many."""
        n = 0
        while True:
            try:
                event = self._inbox.get_nowait()
            except queue.Empty:
                return n
            if isinstance(event, _Stop):
                return n
            self._dispatch(event)
            n += 1

    @property
    def queued(self) -> int:
        """Zalo events not yet settled, the one in flight included (the status line's `queued`). Voice has its own
        `voice=` state."""
        s = self._queue.stats().get(CHANNEL)
        return s.open if s else 0

    # --- event handling ---------------------------------------------------------------------------------------------

    def _dispatch(self, event: Event) -> None:
        match event:
            case ReaderState():
                self._on_reader_state(event)
            case OrderExtracted(order=o):
                if self._is_current(o.key, event):
                    self._order = o
                    self._publish(o)
            case NotAnOrder(key=k, reason=r):
                if self._is_current(k, event):
                    self._settle(NOT_AN_ORDER, r)
            case OrderPublished(key=k, body=body):
                if self._is_current(k, event):
                    order_id = body.get("id") if isinstance(body, dict) else None
                    self._settle(DONE, "", order_id if isinstance(order_id, str) else None)
            case OrderNotApplied(key=k, reason=r):
                if self._is_current(k, event):
                    held = self._order
                    log.warning(
                        "order_not_applied key=%s op=%s date=%s reason=%s trace_id=%s",
                        k,
                        held.op.value if held else "?",
                        held.date if held else "?",
                        r,
                        self._trace_id(),
                    )
                    self._settle(NOT_APPLIED, r)
            case ExtractFailed(key=k, kind=kind, reason=r):
                if self._is_current(k, event):
                    self._on_failure(kind, f"extractor: {r}" if r else "extractor", PipelineState.EXTRACTOR_UNAVAILABLE)
            case PublishFailed(key=k, kind=kind, status=status, reason=r):
                if self._is_current(k, event):
                    state = (
                        PipelineState.PUBLISHER_UNAUTHORIZED
                        if status in (401, 403)
                        else PipelineState.PUBLISHER_UNAVAILABLE
                    )
                    detail = f"publisher {status if status is not None else 'network'}" + (f": {r}" if r else "")
                    self._on_failure(kind, detail, state)
            case EventQueued() | RetryDue():
                pass  # the pump below takes the next event when one is due
        self._pump()

    def _pump(self) -> None:
        """Take events while idle. An event settled without a command (a skip) lets the next one be taken at once."""
        while not self._closed and self._current is None:
            rec = self._queue.take(
                CHANNEL, skip=self._skip_channels
            )  # only Zalo events; voice has its own consumer until ADR-0019 step 4
            if rec is None:
                return
            self._start(rec)

    def _start(self, rec: Record) -> None:
        self._current, self._taken_at = rec, self._clock()
        try:
            m = to_message(rec.event)
        except ValueError:
            log.warning("message_failed key=%s kind=PERMANENT reason=%s", rec.id, INVALID_EVENT)
            self._settle(FAILED, INVALID_EVENT)
            return
        self._message = m
        if m.is_self and not self.include_own_messages:
            self._skip("own message")
        elif not m.sender.strip():
            self._skip("no sender name")
        elif rec.line is not None:  # an earlier attempt stored its line: re-send it, the model is not asked again
            self._order = order_from_line(rec.line)
            self._publish(self._order)
        else:
            assert self._extractor is not None
            self._extractor.extract(m)

    def _skip(self, reason: str) -> None:
        assert self._current is not None
        log.info("message_skipped key=%s reason=%s", self._current.id, reason)
        self._settle(SKIPPED, reason)

    def _on_reader_state(self, event: ReaderState) -> None:
        if event.state != self.reader_state:
            self.reader_state = event.state
            level = logging.INFO if event.state is ReaderStatus.READY else logging.WARNING
            log.log(level, "reader_state state=%s", event.state.value)
            self._emit_status()
        if event.fatal:
            log.error("reader_gave_up state=%s: stopping", event.state.value)
            self.running = False
            self._closed = True
            self._inbox.put(_STOP)

    def _on_failure(self, kind: FailureKind, reason: str, systemic_state: PipelineState) -> None:
        assert self._current is not None
        rec = self._current
        if kind is FailureKind.PERMANENT:
            log.warning("message_failed key=%s kind=PERMANENT reason=%s trace_id=%s", rec.id, reason, self._trace_id())
            self._settle(FAILED, reason)
        elif kind is FailureKind.PER_MESSAGE:
            n = rec.attempts + 1
            delay = self._backoff(n)
            after = self._queue.release(rec.channel, rec.id, delay=delay, count_attempt=True, reason=reason)
            if after.state is State.SETTLED:  # that was the last attempt: the queue dead-lettered it
                log.warning(
                    "message_failed key=%s kind=PER_MESSAGE attempts=%d: giving up trace_id=%s",
                    rec.id,
                    after.attempts,
                    self._trace_id(),
                )
                self._log_settled(RETRY_CAP, reason)
                self._complete()
            else:
                log.warning(
                    "message_retry key=%s attempt=%d delay=%gs reason=%s trace_id=%s",
                    rec.id,
                    n,
                    delay,
                    reason,
                    self._trace_id(),
                )
                self._wait(delay)
        else:  # SYSTEMIC: no attempt counted, nothing settled, retried without limit; the queue waits
            self._systemic_failures += 1
            self._set_pipeline(systemic_state)
            delay = self._backoff(self._systemic_failures)
            self._queue.release(rec.channel, rec.id, delay=delay, count_attempt=False)
            self._wait(delay)

    # --- helpers ----------------------------------------------------------------------------------------------------

    def _is_current(self, key: str, event: Event) -> bool:
        if self._current is not None and self._current.id == key:
            return True
        log.warning("event_ignored type=%s key=%s (not the message in flight)", type(event).__name__, key)
        return False

    def _publish(self, o: Order) -> None:
        assert self._publisher is not None and self._current is not None
        self._queue.mark_sent(self._current.channel, self._current.id, order_to_line(o))
        self._publisher.publish(o, self._current.event.traceparent)

    def _settle(self, status: str, reason: str, order_id: str | None = None) -> None:
        assert self._current is not None
        self._queue.settle(self._current.channel, self._current.id, Outcome(status, reason, order_id))
        self._log_settled(status, reason)
        self._complete()

    def _log_settled(self, status: str, reason: str) -> None:
        """ADR-0019 rule 9: one line per decision, with the outcome and the trace id, never text or a name."""
        assert self._current is not None
        rec = self._current
        log.info(
            "event_settled channel=%s type=%s key=%s status=%s reason=%s attempts=%d duration_ms=%d trace_id=%s",
            rec.channel,
            rec.event.type,
            rec.id,
            status,
            reason or "-",
            rec.attempts,
            int((self._clock() - self._taken_at) * 1000),
            self._trace_id(),
        )

    def _complete(self) -> None:
        """The current event is settled: forget it; the pump takes the next one."""
        self._current, self._message, self._order = None, None, None
        self._systemic_failures = 0
        self._set_pipeline(PipelineState.OK)

    def _wait(self, delay: float) -> None:
        """The current event went back to the queue with a delay: be idle, and look again when it is due."""
        assert self._current is not None
        key = self._current.id
        self._current, self._message, self._order = None, None, None
        self._cancel_timer()
        self._timer = self._schedule(delay, lambda: self.notify(RetryDue(key)))

    def _trace_id(self) -> str:
        return trace_id(self._current.event.traceparent) if self._current else "-"

    def _backoff(self, n: int) -> float:
        return float(min(self.base_backoff * (2 ** (n - 1)), self.max_backoff))

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _set_pipeline(self, state: PipelineState) -> None:
        if state == self.pipeline_state:
            return
        previous, self.pipeline_state = self.pipeline_state, state
        self._state_logged_at = self._clock()
        if state is PipelineState.OK:
            log.warning("pipeline_state state=OK (recovered from %s)", previous.value)
        else:
            log.error("pipeline_state state=%s: %s", state.value, _ACTION[state])
        self._emit_status()

    def _tick(self) -> None:
        """Take a due event when idle (a retry delay that ran out after a restart), and repeat a non-OK pipeline
        state in the log every `repeat_state_seconds` while it lasts."""
        self._pump()
        if self.pipeline_state is PipelineState.OK:
            return
        now = self._clock()
        if now - self._state_logged_at >= self.repeat_state_seconds:
            self._state_logged_at = now
            log.error(
                "pipeline_state state=%s still (retrying without limit): %s",
                self.pipeline_state.value,
                _ACTION[self.pipeline_state],
            )

    def _emit_status(self) -> None:
        if self._on_status is not None:
            reader = self.reader_state.value if self.reader_state else "STARTING"
            self._on_status(f"reader={reader} pipeline={self.pipeline_state.value} queued={self.queued}")


_ACTION = {
    PipelineState.OK: "",
    PipelineState.PUBLISHER_UNAUTHORIZED: "Supabase rejected the API key (401/403); fix SUPABASE_API_KEY",
    PipelineState.PUBLISHER_UNAVAILABLE: "Supabase is unreachable or overloaded; check the network and Supabase status",
    PipelineState.EXTRACTOR_UNAVAILABLE: "Ollama is not reachable or the model is missing; start Ollama",
}

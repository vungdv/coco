"""One try at one voice event taken from the intake queue: understand, find the customer, write one line, settle
(spec v3 §5.1, V8; order-intake 2.design.md "Voice handling").

The rules of the old in-loop worker stay; what changes is where a command waits between tries: in the queue, by
`release`, so no Zalo event is taken while it waits (order-intake 3.4), and a restart picks it up again.

- The deadline (3.2): every call gets at most the time left before the event's deadline. A try that cannot start in
  time, or a retry that would wait past it, settles the command instead.
- `result_unknown` (3.8): at the deadline, a command whose line was sent with no final answer is settled
  `result_unknown`, because the line may be stored; one that sent nothing is settled `assistant_error`.
- One line per command (7.1): `mark_sent` stores the line before each `POST`; a later try re-sends that line under the
  same key and does not ask the model again.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from zalo_order_assistant.channels.voice.channel import RESULT_UNKNOWN
from zalo_order_assistant.channels.voice.event import CHANNEL, to_command
from zalo_order_assistant.events import FailureKind, Op, Order, OrderNotApplied, OrderPublished, PublishFailed
from zalo_order_assistant.intake_queue.port import IntakeQueue, Outcome, Record, State, StateError
from zalo_order_assistant.order_line import order_from_line, order_to_line
from zalo_order_assistant.shared.model_adapter import ModelTimeout, ModelUnavailable
from zalo_order_assistant.shared.trace_context import trace_id
from zalo_order_assistant.voice_commands.apply import add_instead, done, plan
from zalo_order_assistant.voice_commands.model import Command, Failed
from zalo_order_assistant.voice_commands.names import resolve_customer
from zalo_order_assistant.voice_commands.ports import LinePublisher, Parser

log = logging.getLogger(__name__)

BASE_BACKOFF_SECONDS = 2.0
MIN_CALL_SECONDS = 1.0  # a call with less time than this is not started


@dataclass
class _Try:
    rec: Record
    command: Command | None
    deadline: float
    started: float
    sent: bool
    op: str | None = None

    @property
    def trace(self) -> str:
        return trace_id(self.rec.event.traceparent)


class VoiceHandler:
    def __init__(
        self,
        queue: IntakeQueue,
        parser: Parser,
        publisher: LinePublisher,
        *,
        clock: Callable[[], float] = time.time,
        max_backoff_seconds: float = 60.0,
        set_state: Callable[[str], None] = lambda _: None,
    ) -> None:
        self._queue, self._parser, self._publisher = queue, parser, publisher
        self._clock, self._max_backoff, self._set_state = clock, max_backoff_seconds, set_state
        self._systemic = 0
        self.current: str | None = None  # the id of the event being tried, for a clean stop

    def handle(self, rec: Record) -> float | None:
        """One try at a taken voice event. Returns the delay before its next try, or None when it is settled."""
        self.current = rec.id
        try:
            return self._handle(rec)
        finally:
            self.current = None

    def _handle(self, rec: Record) -> float | None:
        t = _Try(rec, None, 0.0, time.monotonic(), rec.sent)
        try:
            t.command, t.deadline = to_command(rec.event)
        except ValueError:
            return self._finish(t, "failed", Failed("assistant_error", "invalid event").result())
        try:
            return self._try(t)
        except Exception as exc:  # a bug must not leave the chef on "working" (V9)
            log.error("voice_crashed id=%s error_type=%s trace_id=%s", rec.id, type(exc).__name__, t.trace)
            rec_now = self._queue.get(CHANNEL, rec.id)
            if rec_now is None or rec_now.state is not State.PROCESSING:
                return None
            return (
                self._expire(t, "crash")
                if t.sent
                else self._finish(t, "failed", Failed("assistant_error", "crash").result())
            )

    # --- one try --------------------------------------------------------------------------------------------------

    def _try(self, t: _Try) -> float | None:
        assert t.command is not None
        if t.rec.line is not None:  # a line was sent before: send the same one, do not ask the model again
            order: Order | Failed = order_from_line(t.rec.line)
        else:
            left = self._left(t)
            if left < MIN_CALL_SECONDS:
                return self._expire(t, "deadline")
            try:
                parsed = self._parser.parse(t.command, timeout=left)
            except ModelUnavailable:
                self._set_state("EXTRACTOR_UNAVAILABLE")
                return self._retry(t, count=False, reason="model unavailable")
            except ModelTimeout:
                return self._retry(t, count=True, reason="model timeout")
            if isinstance(parsed, Failed):
                return self._finish(t, "failed", parsed.result())
            t.op = parsed.op
            order = plan(t.command, parsed, resolve_customer(parsed.customer, t.command.orders))
        if isinstance(order, Failed):
            return self._finish(t, "failed", order.result())
        event = self._send(t, order)
        # V8: nothing open, or a replay of a run that already fell back to add
        if order.op is Op.SET and (
            isinstance(event, OrderNotApplied)
            or (isinstance(event, PublishFailed) and event.reason == "idempotency_conflict")
        ):
            order = add_instead(order)
            event = self._send(t, order)
        if event is None:
            return self._expire(t, "deadline")
        if isinstance(event, OrderPublished):
            self._set_state("OK")
            body = event.body or {}
            return self._finish(t, "done", done(body), str(body.get("id")) if body.get("id") else None)
        if isinstance(event, OrderNotApplied):
            self._set_state("OK")
            return self._finish(t, "failed", Failed("no_open_order").result())
        if event.kind is FailureKind.SYSTEMIC:
            self._set_state("PUBLISHER_UNAUTHORIZED" if event.status in (401, 403) else "PUBLISHER_UNAVAILABLE")
            return self._retry(t, count=False, reason=f"publisher {event.status or event.reason}")
        self._set_state("OK")
        return self._finish(t, "failed", Failed("order_api_error", f"{event.status} {event.reason}").result())

    def _send(self, t: _Try, order: Order) -> OrderPublished | OrderNotApplied | PublishFailed | None:
        """Store the line, then send it with at most the time left. None when there is no time to send."""
        left = self._left(t)
        if left < MIN_CALL_SECONDS:
            return None
        self._queue.mark_sent(CHANNEL, t.rec.id, order_to_line(order))
        t.sent = True
        return self._publisher.publish_now(order, t.rec.event.traceparent, timeout=left)

    # --- endings --------------------------------------------------------------------------------------------------

    def _retry(self, t: _Try, *, count: bool, reason: str) -> float | None:
        if count:
            n = t.rec.attempts + 1
        else:
            self._systemic += 1
            n = self._systemic
        delay = float(min(BASE_BACKOFF_SECONDS * 2 ** (n - 1), self._max_backoff))
        if self._left(t) - delay < MIN_CALL_SECONDS:  # the next try could not start before the deadline
            return self._expire(t, reason)
        after = self._queue.release(CHANNEL, t.rec.id, delay=delay, count_attempt=count, reason=reason)
        if after.state is State.SETTLED:  # the last try: dead-lettered, and the channel acks it
            self._log(t, after.outcome.status if after.outcome else "", reason, after.attempts)
            return None
        log.warning(
            "voice_retry id=%s reason=%s attempts=%d delay_s=%g trace_id=%s",
            t.rec.id,
            reason,
            after.attempts,
            delay,
            t.trace,
        )
        return delay

    def _expire(self, t: _Try, reason: str) -> float | None:
        """No time left: `result_unknown` if a line went out with no final answer, else an assistant error."""
        if t.sent:
            return self._finish(t, "failed", {"error": RESULT_UNKNOWN, "detail": reason})
        return self._finish(t, "failed", Failed("assistant_error", reason).result())

    def _finish(self, t: _Try, status: str, result: dict, order_id: str | None = None) -> float | None:
        self._systemic = 0
        try:
            self._queue.settle(CHANNEL, t.rec.id, Outcome(status, str(result.get("error", "")), order_id, result))
        except StateError:  # no longer ours to settle
            log.error("voice_settle_refused id=%s trace_id=%s", t.rec.id, t.trace)
            return None
        self._log(t, status, result.get("error"), t.rec.attempts)
        return None

    def _left(self, t: _Try) -> float:
        return t.deadline - self._clock()

    def _log(self, t: _Try, status: str, error: object, attempts: int) -> None:
        log.info(
            "voice_command id=%s op=%s outcome=%s error=%s attempts=%d latency_ms=%d trace_id=%s",
            t.rec.id,
            t.op,
            status,
            error,
            attempts,
            (time.monotonic() - t.started) * 1000,
            t.trace,
        )

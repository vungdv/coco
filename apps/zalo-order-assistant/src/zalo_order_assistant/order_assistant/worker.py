"""The Order Assistant: the intake queue's one consumer (ADR-0019 step 4; order-intake 2.design.md "Order
Assistant").

One event at a time: take it, pick the intent from its channel (the channel of its `source`), run the intent's steps,
store the line (`mark_sent`), send it, and settle or release the event. It owns the event's trace, the decision log
line and the one retry policy. It reads no source and answers none, and it knows no channel by name.

Guarantees: an event is settled only after its line is stored in the ledger or the reason it made none is known; a
later try re-sends the stored line without the model; only a per-message failure counts a try; a systemic failure is
retried until it passes, or until the event's deadline.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from zalo_order_assistant.events import FailureKind, Order, PublishFailed, PublishResult
from zalo_order_assistant.intake_queue.port import IntakeQueue, Outcome, Record, State, StateError
from zalo_order_assistant.order_assistant.intent import AnyIntent, Failure
from zalo_order_assistant.order_assistant.reading import read_line
from zalo_order_assistant.order_line import order_from_line, order_to_line
from zalo_order_assistant.ports import LinePublisher
from zalo_order_assistant.shared.model_adapter import ModelInvalid, ModelTimeout, ModelUnavailable
from zalo_order_assistant.shared.retry import RetryPolicy
from zalo_order_assistant.shared.trace_context import trace_id, traced

log = logging.getLogger(__name__)

MIN_CALL_SECONDS = 1.0  # a call with less time than this before the deadline is not started


@dataclass
class _Try:
    rec: Record
    intent: AnyIntent
    case: Any = None
    order: Order | None = None
    deadline: float | None = None
    sent: bool = False
    started: float = field(default_factory=time.monotonic)

    @property
    def trace(self) -> str:
        return trace_id(self.rec.event.traceparent)


class OrderAssistant:
    def __init__(
        self,
        queue: IntakeQueue,
        intents: Iterable[AnyIntent],
        publisher: LinePublisher,
        *,
        retry: RetryPolicy | None = None,
        skip: Collection[str] = (),
        clock: Callable[[], float] = time.time,
    ) -> None:
        """`skip` names channels that have no intent in this process (voice off): their events wait, untouched."""
        self.queue, self.publisher = queue, publisher
        self.intents = {i.name: i for i in intents}
        self.retry = retry or RetryPolicy()
        self._skip, self._clock = tuple(skip), clock
        self._current: Record | None = None
        self._due: float | None = None  # when the event last released for a retry is due
        self._systemic: dict[str, int] = {}  # systemic failures in a row, per channel: they count no try

    def step(self) -> bool:
        """Take the event that is due and try it once. False when none is due."""
        rec = self.queue.take(skip=self._skip)
        if rec is None:
            if self._due is not None and self._clock() >= self._due:
                self._due = None
            return False
        self._current, self._due = rec, None
        try:
            with traced(rec.event.traceparent):
                self._handle(_Try(rec, self.intents[rec.channel], sent=rec.sent))
        except StateError:  # no longer ours: released by a stop while this try was still running
            log.error(
                "event_settle_refused channel=%s key=%s trace_id=%s",
                rec.channel,
                rec.id,
                trace_id(rec.event.traceparent),
            )
        finally:
            self._current = None
        return True

    def due_in(self) -> float | None:
        """Seconds until the event waiting for its retry is due, or None."""
        return None if self._due is None else max(self._due - self._clock(), 0.0)

    def release_current(self) -> None:
        """Put the event being tried back with no try counted, when a stop cannot wait for it (order-intake 1.3). Its
        late result is then refused by the queue."""
        rec = self._current
        if rec is None:
            return
        try:
            self.queue.release(rec.channel, rec.id, delay=0, count_attempt=False)
            log.info("stopped_mid_event channel=%s key=%s", rec.channel, rec.id)
        except StateError:
            pass  # it settled meanwhile

    # --- one try ------------------------------------------------------------------------------------------------------

    def _handle(self, t: _Try) -> None:
        try:
            t.case = t.intent.open(t.rec)
        except ValueError:
            self._settle(t, t.intent.invalid())
            return
        try:
            self._run(t)
        except StateError:
            raise
        except Exception as error:
            self._apply(t, self._crashed(t, "worker", error))

    def _run(self, t: _Try) -> None:
        if (outcome := t.intent.admit(t.case)) is not None:
            self._settle(t, outcome)
            return
        t.deadline = t.intent.deadline(t.case)
        if t.rec.line is not None:  # a line was sent before: send the same one, do not ask the model again
            self._write(t, order_from_line(t.rec.line))
            return
        left = self._left(t)
        if left is not None and left < MIN_CALL_SECONDS:
            self._settle(t, t.intent.expired(t.case, t.sent, "deadline"))
            return
        try:
            read = read_line(t.intent, t.case, left)
        except (ModelUnavailable, ModelTimeout, ModelInvalid) as error:
            self._apply(t, t.intent.model_failed(t.case, error))
            return
        except Exception as error:
            self._apply(t, self._crashed(t, "read", error))
            return
        if isinstance(read, Outcome):
            self._settle(t, read)
        else:
            self._write(t, read)

    def _write(self, t: _Try, order: Order) -> None:
        result = self._send(t, order)
        if isinstance(result, PublishResult) and (other := t.intent.fallback(order, result)) is not None:
            order, result = other, self._send(t, other)
        if isinstance(result, Failure | Outcome):
            self._apply(t, result)
        elif isinstance(result, PublishFailed) and result.kind is FailureKind.SYSTEMIC:
            self._apply(t, t.intent.send_failed(result))
        else:
            self._settle(t, t.intent.concluded(t.case, order, result))

    def _send(self, t: _Try, order: Order) -> PublishResult | Failure | Outcome:
        """Store the line, then send it with at most the time left."""
        left = self._left(t)
        if left is not None and left < MIN_CALL_SECONDS:
            return t.intent.expired(t.case, t.sent, "deadline")
        self.queue.mark_sent(t.rec.channel, t.rec.id, order_to_line(order))
        t.sent, t.order = True, order
        try:
            return self.publisher.publish_now(order, t.rec.event.traceparent, timeout=left)
        except Exception as error:
            return self._crashed(t, "send", error)

    def _crashed(self, t: _Try, stage: str, error: Exception) -> Failure | Outcome:
        answer = t.intent.crashed(t.case, stage, t.sent, error)
        if answer is None:  # the intent does not handle it: an unclean exit, which counts a try at the next start
            raise error
        return answer

    def _left(self, t: _Try) -> float | None:
        return None if t.deadline is None else t.deadline - self._clock()

    # --- endings ------------------------------------------------------------------------------------------------------

    def _apply(self, t: _Try, result: Failure | Outcome) -> None:
        if isinstance(result, Outcome):
            self._settle(t, result)
        else:
            self._retry(t, result)

    def _retry(self, t: _Try, failure: Failure) -> None:
        channel = t.rec.channel
        if failure.state:
            t.intent.status.set(failure.state)
        count = failure.kind is FailureKind.PER_MESSAGE
        if count:
            n = t.rec.attempts + 1
        else:
            n = self._systemic[channel] = self._systemic.get(channel, 0) + 1
        delay = self.retry.delay(n)
        left = self._left(t)
        if left is not None and left - delay < MIN_CALL_SECONDS:  # the next try could not start in time
            self._settle(t, t.intent.expired(t.case, t.sent, failure.reason))
            return
        after = self.queue.release(channel, t.rec.id, delay=delay, count_attempt=count, reason=failure.reason)
        if after.state is State.SETTLED:  # that was the last try: the queue dead-lettered it
            assert after.outcome is not None
            self._record(t, after, after.outcome)
            return
        self._due = self._clock() + delay
        if event := t.intent.retry_event(failure):
            log.warning(
                "%s channel=%s key=%s reason=%s attempt=%d delay=%gs trace_id=%s",
                event,
                channel,
                t.rec.id,
                failure.reason,
                n,
                delay,
                t.trace,
            )

    def _settle(self, t: _Try, outcome: Outcome) -> None:
        self.queue.settle(t.rec.channel, t.rec.id, outcome)
        self._record(t, t.rec, outcome)

    def _record(self, t: _Try, rec: Record, outcome: Outcome) -> None:
        """ADR-0019 rule 9: one line per decision, with the intent and its version, never text or a name."""
        self._systemic.pop(rec.channel, None)
        log.info(
            "event_settled channel=%s type=%s key=%s intent=%s intent_version=%d op=%s status=%s reason=%s attempts=%d"
            " duration_ms=%d trace_id=%s",
            rec.channel,
            rec.event.type,
            rec.id,
            t.intent.name,
            t.intent.version,
            t.order.op.value if t.order else "-",
            outcome.status,
            outcome.reason or "-",
            rec.attempts,
            int((time.monotonic() - t.started) * 1000),
            t.trace,
        )
        t.intent.settled(t.case, rec, t.order, outcome)

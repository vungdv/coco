"""The Order Assistant: the one consumer of the `inbox.*` queues (ADR-0019 step 4, ADR-0021; order-intake 2.design.md
"Order Assistant").

One event at a time: dequeue it, pick the intent from the queue it came from, run the intent's steps, checkpoint the
line, send it, and end the event with an `ack` that publishes its outcome (to the `journal`, and to the event's
`replyto`), or with a `nack`. It owns the event's trace, the decision log line, the one retry policy and the limit on
tries. It reads no source and answers none, and it knows no channel by name.

Guarantees: an event is acked only after its line is stored in the ledger or the reason it made none is known; a later
try re-sends the checkpointed line without the model; only a per-message failure counts a try; a systemic failure is
retried until it passes, or until the event's deadline; an event that has used its tries is given up before its data is
read.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from zalo_order_assistant.contracts import outcome as outcome_event
from zalo_order_assistant.contracts.outcome import Outcome
from zalo_order_assistant.contracts.queues import JOURNAL, inbox
from zalo_order_assistant.events import FailureKind, Order, PublishFailed, PublishResult
from zalo_order_assistant.intake_queue import Delivery, EventQueue, StateError
from zalo_order_assistant.journal import Journal
from zalo_order_assistant.order_assistant.intent import AnyIntent, RetryableFailure
from zalo_order_assistant.order_assistant.reading import read_line
from zalo_order_assistant.order_line import order_from_line, order_to_line
from zalo_order_assistant.ports import LinePublisher
from zalo_order_assistant.shared.model_adapter import ModelError
from zalo_order_assistant.shared.retry import RetryPolicy
from zalo_order_assistant.shared.trace_context import trace_id, traced

log = logging.getLogger(__name__)

MIN_CALL_SECONDS = 1.0  # a call with less time than this before the deadline is not started
INTERRUPTED = "interrupted"  # the reason when the last delivery was cut off by an unclean exit (order-intake 1.4)


@dataclass
class _Try:
    d: Delivery
    intent: AnyIntent
    case: Any = None
    order: Order | None = None
    deadline: float | None = None
    sent: bool = False  # a line was checkpointed: it may have gone out
    started: float = field(default_factory=time.monotonic)

    @property
    def trace(self) -> str:
        return trace_id(self.d.event.traceparent)


class OrderAssistant:
    def __init__(
        self,
        queue: EventQueue,
        intents: Iterable[AnyIntent],
        publisher: LinePublisher,
        journal: Journal,
        *,
        max_attempts: int = 5,
        retry: RetryPolicy | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """`intents` are in priority order: an earlier intent's inbox is served first. A channel with no intent here
        (voice off) has its inbox left untouched, so its events wait for a start that has the intent."""
        self.queue, self.publisher, self.journal = queue, publisher, journal
        self.intents = {inbox(i.name): i for i in intents}
        self.max_attempts = max_attempts
        self.retry = retry or RetryPolicy()
        self._clock = clock
        self._current: Delivery | None = None
        self._systemic: dict[str, int] = {}  # systemic failures in a row, per channel: they count no try

    def step(self, wait: float = 0) -> bool:
        """Write the outcomes that wait, then take the event that is due, waiting up to `wait` seconds for one, and try
        it once. False when none is due."""
        self.journal.drain()
        d = self.queue.dequeue(list(self.intents), wait=wait)
        if d is None:
            return False
        self._current = d
        try:
            with traced(d.event.traceparent):
                self._handle(_Try(d, self.intents[d.queue], sent=d.checkpoint is not None))
        except StateError:  # no longer ours: put back by a stop while this try was still running
            log.error(
                "event_ack_refused queue=%s key=%s trace_id=%s", d.queue, d.event.id, trace_id(d.event.traceparent)
            )
        finally:
            self._current = None
        self.journal.drain()
        return True

    def release_current(self) -> None:
        """Put the event being tried back with no try counted, when a stop cannot wait for it (order-intake 1.3). Its
        late result is then refused by the queue."""
        d = self._current
        if d is None:
            return
        try:
            self.queue.nack(d, delay=0, count_attempt=False)
            log.info("stopped_mid_event queue=%s key=%s", d.queue, d.event.id)
        except StateError:
            pass  # it was acked meanwhile

    # --- one try ------------------------------------------------------------------------------------------------------

    def _handle(self, t: _Try) -> None:
        if (
            t.d.attempts >= self.max_attempts
        ):  # before the data is read: an input that crashes us must not do so for ever
            self._give_up(t, INTERRUPTED if t.d.cut_off else "attempts used")
            return
        try:
            t.case = t.intent.open(t.d)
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
        if t.d.checkpoint is not None:  # a line was sent before: send the same one, do not ask the model again
            self._write(t, order_from_line(t.d.checkpoint))
            return
        left = self._left(t)
        if left is not None and left < MIN_CALL_SECONDS:
            self._settle(t, t.intent.expired(t.case, t.sent, "deadline"))
            return
        try:
            read = read_line(t.intent, t.case, left)
        except ModelError as error:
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
        if isinstance(result, RetryableFailure | Outcome):
            self._apply(t, result)
        elif isinstance(result, PublishFailed) and result.kind is FailureKind.SYSTEMIC:
            self._apply(t, t.intent.send_failed(result))
        else:
            self._settle(t, t.intent.concluded(t.case, order, result))

    def _send(self, t: _Try, order: Order) -> PublishResult | RetryableFailure | Outcome:
        """Store the line, then send it with at most the time left."""
        left = self._left(t)
        if left is not None and left < MIN_CALL_SECONDS:
            return t.intent.expired(t.case, t.sent, "deadline")
        self.queue.checkpoint(t.d, order_to_line(order))
        t.sent, t.order = True, order
        try:
            return self.publisher.publish_now(order, t.d.event.traceparent, timeout=left)
        except Exception as error:
            return self._crashed(t, "send", error)

    def _crashed(self, t: _Try, stage: str, error: Exception) -> RetryableFailure | Outcome:
        answer = t.intent.crashed(t.case, stage, t.sent, error)
        if answer is None:  # the intent does not handle it: an unclean exit, which counts a try at the next start
            raise error
        return answer

    def _left(self, t: _Try) -> float | None:
        return None if t.deadline is None else t.deadline - self._clock()

    # --- endings ------------------------------------------------------------------------------------------------------

    def _apply(self, t: _Try, result: RetryableFailure | Outcome) -> None:
        if isinstance(result, Outcome):
            self._settle(t, result)
        else:
            self._retry(t, result)

    def _retry(self, t: _Try, failure: RetryableFailure) -> None:
        channel = t.intent.name
        if failure.state:
            t.intent.status.set(failure.state)
        count = failure.kind is FailureKind.PER_MESSAGE
        if count:
            n = t.d.attempts + 1
        else:
            n = self._systemic[channel] = self._systemic.get(channel, 0) + 1
        delay = self.retry.delay(n)
        left = self._left(t)
        if left is not None and left - delay < MIN_CALL_SECONDS:  # the next try could not start in time
            self._settle(t, t.intent.expired(t.case, t.sent, failure.reason))
            return
        if count and n >= self.max_attempts:  # that was the last try
            self._give_up(t, failure.reason, attempts=n)
            return
        self.queue.nack(t.d, delay=delay, count_attempt=count)
        if event := t.intent.retry_event(failure):
            log.warning(
                "%s channel=%s key=%s reason=%s attempt=%d delay=%gs trace_id=%s",
                event,
                channel,
                t.d.event.id,
                failure.reason,
                n,
                delay,
                t.trace,
            )

    def _give_up(self, t: _Try, reason: str, *, attempts: int | None = None) -> None:
        self._settle(t, t.intent.given_up(t.sent, reason), attempts)

    def _settle(self, t: _Try, outcome: Outcome, attempts: int | None = None) -> None:
        """One ack ends the input and stores its outcome for the journal and for whoever asked for the answer."""
        event = outcome_event.to_event(t.d.event, t.intent.name, outcome)
        publish = [(JOURNAL, event)]
        if t.d.event.replyto:
            publish.append((t.d.event.replyto, event))
        self.queue.ack(t.d, publish=publish)
        self._record(t, outcome, t.d.attempts if attempts is None else attempts)

    def _record(self, t: _Try, outcome: Outcome, attempts: int) -> None:
        """ADR-0019 rule 9: one line per decision, with the intent and its version, never text or a name."""
        d = t.d
        self._systemic.pop(t.intent.name, None)
        log.info(
            "event_settled channel=%s type=%s key=%s intent=%s intent_version=%d op=%s status=%s reason=%s attempts=%d"
            " duration_ms=%d trace_id=%s",
            t.intent.name,
            d.event.type,
            d.event.id,
            t.intent.name,
            t.intent.version,
            t.order.op.value if t.order else "-",
            outcome.status,
            outcome.reason or "-",
            attempts,
            int((time.monotonic() - t.started) * 1000),
            t.trace,
        )
        t.intent.settled(t.case, d, t.order, outcome)

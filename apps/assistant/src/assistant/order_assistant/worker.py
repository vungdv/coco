"""The Order Assistant worker: it tries one inbox event and says how the event ends (ADR-0019 step 4, ADR-0021;
order-intake 2.design.md "Order Assistant").

The worker answers `Settled`, `Retry` or `Dropped`. It knows no queue and no channel by name. It owns the event's trace,
the decision log line (the only record of an input that made no order, ADR-0030), the one retry policy and the limit on
tries. Its steps follow the design's main flow: open, deadline, load, then a stored line or get_request, ask and plan,
then save and apply one line, then conclude.

Guarantees: an event is acked only after its line is stored in the ledger or the reason it made none is known; a later
try re-sends the checkpointed line without the model; only a per-message failure counts a try; a systemic failure is
retried until it passes, or until the event's deadline; an event that has used its tries is given up before its data is
read. The tries live in the worker's memory: a restart forgets them.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from assistant.contracts import outcome as outcome_event
from assistant.contracts.model import ModelError, ModelRequest
from assistant.contracts.outcome import Outcome
from assistant.events import FailureKind, Order, PublishFailed
from assistant.intake_queue import CloudEvent
from assistant.order_assistant.intent import AnyIntent, RetryableFailure, Stage
from assistant.order_assistant.state import Key, WorkerState, key_of
from assistant.order_line import order_from_line, order_to_line
from assistant.ports import AnswerModel, LinePublisher
from assistant.shared.retry import RetryPolicy
from assistant.shared.trace_context import trace_id, traced

log = logging.getLogger(__name__)

MIN_CALL_SECONDS = 1.0  # a call with less time than this before the deadline is not started


@dataclass(frozen=True)
class _Ending:
    """What `forget` needs to log the decision of a settled event."""

    d: CloudEvent
    intent: AnyIntent
    case: Any
    order: Order | None
    started: float


@dataclass(frozen=True)
class Settled:
    """The event ends. `publish` holds the events to send before the event is acked; `OrderAssistant.forget` is called
    after the ack."""

    outcome: Outcome
    publish: Sequence[tuple[str, CloudEvent]]
    attempts: int
    _ending: _Ending = field(repr=False)


@dataclass(frozen=True)
class Dropped:
    """No intent handles the event's type: it is acked and removed. There is no outcome, because an
    outcome belongs to an intent."""


@dataclass(frozen=True)
class Retry:
    """The event is tried again, due after `delay` seconds."""

    delay: float


@dataclass
class _Try:
    """What one try knows. Each step of the worker ends in a `Settled` or a `Retry`, which it returns."""

    d: CloudEvent
    intent: AnyIntent
    case: Any = None
    order: Order | None = None
    deadline: float | None = None
    attempts: int = 0  # counted tries before this one, kept in the worker's state
    sent: bool = False  # a line was stored: it may have gone out
    started: float = field(default_factory=time.monotonic)

    @property
    def trace(self) -> str:
        return trace_id(self.d.traceparent)

    @property
    def key(self) -> Key:
        return key_of(self.d)


class OrderAssistant:
    def __init__(
        self,
        intents: Iterable[AnyIntent],
        models: Mapping[str, AnswerModel],
        publisher: LinePublisher,
        *,
        max_attempts: int = 5,
        retry: RetryPolicy | None = None,
        clock: Callable[[], float] = time.time,
        state: WorkerState | None = None,
    ) -> None:
        """`intents` are in priority order: an earlier intent's events are served first. `models` holds the model each
        intent's requests go to, by the intent's name."""
        self.publisher = publisher
        intents = list(intents)
        if missing := [i.name for i in intents if i.name not in models]:  # at the start, not at the first message
            raise ValueError(f"no model for intent: {', '.join(missing)}")
        self.models = models
        self.intents = {i.event_type: i for i in intents}  # routed on the event's `type`, not on its queue
        self.max_attempts = max_attempts
        self.retry = retry or RetryPolicy()
        self._clock = clock
        self.state = state or WorkerState()

    def process(self, d: CloudEvent) -> Settled | Retry | Dropped:
        """Try the event once and say how it ends. Raises an error no intent handles: an unclean exit, after which the
        queue gives the event again at the next start, with its tries lost (design, open problems 1 and 7)."""
        if (intent := self.intents.get(d.type)) is None:
            log.error(
                "event_dropped reason=unknown_type type=%s key=%s trace_id=%s",
                d.type,
                d.id,
                trace_id(d.traceparent),
            )
            return Dropped()
        with traced(d.traceparent):
            return self._handle(_Try(d, intent))

    def forget(self, result: Settled) -> None:
        """The event was acked: drop its state and log the decision. Only a `Settled` event has a decision line:
        a `Retry` is logged by `_retry`, and a `Dropped` one where it is dropped."""
        e = result._ending
        self.state.delete(key_of(e.d))
        self.state.clear_systemic(e.intent.name)
        with traced(e.d.traceparent):
            self._record(e, result.outcome, result.attempts)

    # --- one try: the main flow, step by step -------------------------------------------------------------------------

    def _handle(self, t: _Try) -> Settled | Retry:
        t.attempts = self.state.attempts(t.key)
        if t.attempts >= self.max_attempts:  # before the data is read: an input that crashes us must not do so for ever
            t.sent = self.state.load(t.key) is not None
            return self._give_up(t, "attempts used")
        try:
            t.case = t.intent.open(t.d)
        except ValueError:  # the one error `open` answers; any other has no case to decide with, so it escapes
            return self._settle(t, t.intent.invalid())
        try:
            return self._run(t)
        except Exception as error:
            return self._apply(t, self._crashed(t, Stage.WORKER, error))

    def _run(self, t: _Try) -> Settled | Retry:
        """deadline, load, then a stored line or get_request, ask and plan; then save and apply one line."""
        t.deadline = t.intent.deadline(t.case)
        line = self.state.load(t.key)
        t.sent = line is not None
        if line is not None:  # sent before: send the same line, skip the model
            order = order_from_line(line)
        else:
            read = self._read(t)
            if not isinstance(read, Order):
                return read
            order = read
        if late := self._late(t):
            return late
        if line is None:
            self.state.save(t.key, order_to_line(order))
        t.sent, t.order = True, order
        return self._apply_line(t, order)

    def _read(self, t: _Try) -> Order | Settled | Retry:
        """get_request, the one model call, plan: the line, or how the event ends when there is none. Writes nothing."""
        try:
            step = t.intent.get_request(t.case)
            if isinstance(step, ModelRequest):
                if late := self._late(t):  # the model call is a call: it needs time
                    return late
                step = t.intent.plan(t.case, self.models[t.intent.name].ask(step, timeout=self._left(t)))
        except ModelError as error:
            return self._apply(t, t.intent.model_failed(t.case, error))
        except Exception as error:
            return self._apply(t, self._crashed(t, Stage.READ, error))
        return step if isinstance(step, Order) else self._settle(t, step)

    def _apply_line(self, t: _Try, order: Order) -> Settled | Retry:
        """Send the stored line with at most the time left, and settle or retry on the answer."""
        try:
            result = self.publisher.publish_now(order, t.d.traceparent, timeout=self._left(t))
        except Exception as error:
            return self._apply(t, self._crashed(t, Stage.SEND, error))
        if isinstance(result, PublishFailed) and result.kind is FailureKind.SYSTEMIC:
            return self._apply(t, t.intent.send_failed(result))
        # stored, not applied, or refused for good: the intent turns it into the outcome
        return self._settle(t, t.intent.conclude(t.case, order, result))

    def _late(self, t: _Try) -> Settled | None:
        """The event settled as expired, when the deadline leaves no time for the next call."""
        left = self._left(t)
        if left is None or left >= MIN_CALL_SECONDS:
            return None
        return self._settle(t, t.intent.expired(t.case, t.sent, "deadline"))

    def _crashed(self, t: _Try, stage: Stage, error: Exception) -> RetryableFailure | Outcome:
        answer = t.intent.crashed(t.case, stage, t.sent, error)
        if answer is None:  # the intent does not handle it: an unclean exit, the queue gives the event again
            raise error
        return answer

    def _left(self, t: _Try) -> float | None:
        return None if t.deadline is None else t.deadline - self._clock()

    # --- endings ------------------------------------------------------------------------------------------------------

    def _apply(self, t: _Try, result: RetryableFailure | Outcome) -> Settled | Retry:
        if isinstance(result, Outcome):
            return self._settle(t, result)
        return self._retry(t, result)

    def _retry(self, t: _Try, failure: RetryableFailure) -> Settled | Retry:
        channel = t.intent.name
        if failure.state:
            t.intent.status.set(failure.state)
        count = failure.kind is FailureKind.PER_MESSAGE
        n = t.attempts + 1 if count else self.state.bump_systemic(channel)
        delay = self.retry.delay(n)
        left = self._left(t)
        if left is not None and left - delay < MIN_CALL_SECONDS:  # the next try could not start in time
            return self._settle(t, t.intent.expired(t.case, t.sent, failure.reason))
        if count and n >= self.max_attempts:  # that was the last try
            return self._give_up(t, failure.reason, attempts=n)
        if count:
            self.state.set_attempts(t.key, n)
        if event := t.intent.retry_event(failure):
            log.warning(
                "%s channel=%s key=%s reason=%s attempt=%d delay=%gs trace_id=%s",
                event,
                channel,
                t.d.id,
                failure.reason,
                n,
                delay,
                t.trace,
            )
        return Retry(delay)

    def _give_up(self, t: _Try, reason: str, *, attempts: int | None = None) -> Settled:
        return self._settle(t, t.intent.given_up(t.sent, reason), attempts)

    def _settle(self, t: _Try, outcome: Outcome, attempts: int | None = None) -> Settled:
        """One ack ends the input. Its outcome is published only to whoever asked for the answer."""
        publish = [(t.d.replyto, outcome_event.to_event(t.d, t.intent.name, outcome))] if t.d.replyto else []
        ending = _Ending(t.d, t.intent, t.case, t.order, t.started)
        return Settled(outcome, publish, t.attempts if attempts is None else attempts, ending)

    def _record(self, e: _Ending, outcome: Outcome, attempts: int) -> None:
        """ADR-0019 rule 9: one line per decision, with the intent and its version, never text or a name."""
        d = e.d
        log.info(
            "event_settled channel=%s type=%s key=%s intent=%s intent_version=%d op=%s status=%s reason=%s attempts=%d"
            " duration_ms=%d trace_id=%s",
            e.intent.name,
            d.type,
            d.id,
            e.intent.name,
            e.intent.version,
            e.order.op.value if e.order else "-",
            outcome.status,
            outcome.reason or "-",
            attempts,
            int((time.monotonic() - e.started) * 1000),
            trace_id(d.traceparent),
        )
        e.intent.settled(e.case, d, e.order, outcome)

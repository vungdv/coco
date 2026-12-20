"""The Order Assistant: the one consumer of the `inbox.*` queues (ADR-0019 step 4, ADR-0021; order-intake 2.design.md
"Order Assistant").

One event at a time: the Runner hands it an event, it picks the intent from the event's `type`, runs the intent's
steps, stores the line in its own state, sends it, and returns how the event ends: `Settled` (the Runner acks it,
publishing the outcome to the event's `replyto` when it has one, then calls `forget`), `Retry` (the Runner nacks it) or
`Dropped` (no intent handles the type: the Runner acks it). It never touches the queue. It owns the event's trace, the
decision log line, the one retry policy and the limit on tries. It reads no source and answers none, and it knows no
channel by name. The decision log line, written by `forget`, is the only record of an input that made no order
(ADR-0030).

The steps, in this order (the intent decides at each; see `intent.py`):

1. `open` the event as the intent's case, and ask for its `deadline`;
2. a line is stored from an earlier try: send it again, with no model; else `read_line` (`get_request`, one model call,
   `plan`) gives a line or an outcome;
3. store the line, then send it once, and `conclude` the answer as the outcome;
4. a failure at any step goes to the intent (`model_failed`, `send_failed`, `crashed`, `expired`, `given_up`), which
   answers with an outcome or a `RetryableFailure`. The worker only sorts that answer: an outcome settles, a failure
   retries.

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
from assistant.contracts.model import ModelError
from assistant.contracts.outcome import Outcome
from assistant.contracts.queues import inbox
from assistant.events import FailureKind, Order, PublishFailed
from assistant.intake_queue import CloudEvent
from assistant.order_assistant.intent import AnyIntent, RetryableFailure, Stage
from assistant.order_assistant.reading import read_line
from assistant.order_assistant.state import WorkerState, key_of
from assistant.order_line import order_from_line, order_to_line
from assistant.ports import AnswerModel, LinePublisher
from assistant.shared.retry import RetryPolicy
from assistant.shared.trace_context import trace_id, traced

log = logging.getLogger(__name__)

MIN_CALL_SECONDS = 1.0  # a call with less time than this before the deadline is not started


@dataclass(frozen=True)
class Settled:
    """The event ends: the Runner acks it, publishing `publish`, then calls `OrderAssistant.forget`."""

    outcome: Outcome
    publish: Sequence[tuple[str, CloudEvent]]
    attempts: int
    _try: _Try = field(repr=False)


@dataclass(frozen=True)
class Dropped:
    """No intent handles the event's type: the Runner acks it, so it is removed. There is no outcome, because an
    outcome belongs to an intent."""


@dataclass(frozen=True)
class Retry:
    """The event is tried again: the Runner nacks it, due after `delay` seconds."""

    delay: float


@dataclass
class _Try:
    d: CloudEvent
    intent: AnyIntent
    case: Any = None
    order: Order | None = None
    deadline: float | None = None
    attempts: int = 0  # counted tries before this one, kept in the worker's state
    sent: bool = False  # a line was stored: it may have gone out
    result: Settled | Retry | None = None
    started: float = field(default_factory=time.monotonic)

    @property
    def trace(self) -> str:
        return trace_id(self.d.traceparent)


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
        """`intents` are in priority order: an earlier intent's inbox is served first. A channel with no intent here
        has its inbox left untouched, so its events wait for a start that has the intent. `models` holds the model
        each intent's requests go to, by the intent's name."""
        self.publisher = publisher
        intents = list(intents)
        if missing := [i.name for i in intents if i.name not in models]:  # at the start, not at the first message
            raise ValueError(f"no model for intent: {', '.join(missing)}")
        self.models = models
        self.intents = {i.event_type: i for i in intents}  # routed on the event's `type`, not on its queue
        self._queues = [inbox(i.name) for i in intents]
        self.max_attempts = max_attempts
        self.retry = retry or RetryPolicy()
        self._clock = clock
        self.state = state or WorkerState()
        self._systemic: dict[str, int] = {}  # systemic failures in a row, per channel: they count no try

    @property
    def queues(self) -> list[str]:
        """The queues this worker serves, in priority order."""
        return list(self._queues)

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
        t = _Try(
            d,
            intent,
            attempts=self.state.attempts(key_of(d)),
            sent=self.state.load(key_of(d)) is not None,
        )
        with traced(d.traceparent):
            self._handle(t)
        assert t.result is not None  # every path of `_handle` ends the try
        return t.result

    def forget(self, result: Settled) -> None:
        """The Runner acked the event: drop its state and log the decision. Only a `Settled` event has a decision line:
        a `Retry` is logged by `_retry`, and a `Dropped` one where it is dropped."""
        t = result._try
        self.state.delete(key_of(t.d))
        with traced(t.d.traceparent):
            self._record(t, result.outcome, result.attempts)

    # --- one try ------------------------------------------------------------------------------------------------------

    def _handle(self, t: _Try) -> None:
        if t.attempts >= self.max_attempts:  # before the data is read: an input that crashes us must not do so for ever
            self._give_up(t, "attempts used")
            return
        try:
            t.case = t.intent.open(t.d)
        except ValueError:  # the one error `open` answers; any other has no case to decide with, so it escapes
            self._settle(t, t.intent.invalid())
            return
        try:
            self._run(t)
        except Exception as error:
            self._apply(t, self._crashed(t, Stage.WORKER, error))

    def _run(self, t: _Try) -> None:
        t.deadline = t.intent.deadline(t.case)
        if (line := self.state.load(key_of(t.d))) is not None:  # sent before: send the same line, skip the model
            self._write(t, order_from_line(line))
            return
        if self._out_of_time(t):
            return
        try:
            read = read_line(t.intent, t.case, self.models[t.intent.name], self._left(t))
        except ModelError as error:
            self._apply(t, t.intent.model_failed(t.case, error))
            return
        except Exception as error:
            self._apply(t, self._crashed(t, Stage.READ, error))
            return
        if isinstance(read, Outcome):
            self._settle(t, read)
        else:
            self._write(t, read)

    def _write(self, t: _Try, order: Order) -> None:
        """Store the line, then send it with at most the time left, and settle or retry on the answer."""
        if self._out_of_time(t):
            return
        self.state.save(key_of(t.d), order_to_line(order))
        t.sent, t.order = True, order
        try:
            result = self.publisher.publish_now(order, t.d.traceparent, timeout=self._left(t))
        except Exception as error:
            self._apply(t, self._crashed(t, Stage.SEND, error))
            return
        if isinstance(result, PublishFailed) and result.kind is FailureKind.SYSTEMIC:
            self._apply(t, t.intent.send_failed(result))
        else:  # stored, not applied, or refused for good: the intent turns it into the outcome
            self._settle(t, t.intent.conclude(t.case, order, result))

    def _out_of_time(self, t: _Try) -> bool:
        """Settle the event as expired when the deadline leaves no time for the next call. True when it did."""
        left = self._left(t)
        if left is None or left >= MIN_CALL_SECONDS:
            return False
        self._settle(t, t.intent.expired(t.case, t.sent, "deadline"))
        return True

    def _crashed(self, t: _Try, stage: Stage, error: Exception) -> RetryableFailure | Outcome:
        answer = t.intent.crashed(t.case, stage, t.sent, error)
        if answer is None:  # the intent does not handle it: an unclean exit, the queue gives the event again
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
            n = t.attempts + 1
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
        if count:
            self.state.set_attempts(key_of(t.d), n)
        t.result = Retry(delay)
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

    def _give_up(self, t: _Try, reason: str, *, attempts: int | None = None) -> None:
        self._settle(t, t.intent.given_up(t.sent, reason), attempts)

    def _settle(self, t: _Try, outcome: Outcome, attempts: int | None = None) -> None:
        """One ack ends the input. Its outcome is published only to whoever asked for the answer."""
        publish = [(t.d.replyto, outcome_event.to_event(t.d, t.intent.name, outcome))] if t.d.replyto else []
        t.result = Settled(outcome, publish, t.attempts if attempts is None else attempts, t)

    def _record(self, t: _Try, outcome: Outcome, attempts: int) -> None:
        """ADR-0019 rule 9: one line per decision, with the intent and its version, never text or a name."""
        d = t.d
        self._systemic.pop(t.intent.name, None)
        log.info(
            "event_settled channel=%s type=%s key=%s intent=%s intent_version=%d op=%s status=%s reason=%s attempts=%d"
            " duration_ms=%d trace_id=%s",
            t.intent.name,
            d.type,
            d.id,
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

"""The intent record: everything about one channel's inputs that the Order Assistant does not decide itself
(ADR-0019 "Intents"; order-intake 2.design.md "Intents").

Code picks the intent from the event's `source` alone. The worker runs an intent's steps in this order, for every
channel: open, admit, guard, ask, check, resolve, then send the line, fall back, conclude. An intent calls the model
only in `ask`, once, with no tools. It never writes to the Order API or the queue. A new channel adds an adapter and an
intent, and changes nothing in the worker.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from assistant.contracts.outcome import Outcome
from assistant.events import FailureKind, Order, OrderNotApplied, OrderPublished, PublishFailed
from assistant.intake_queue import Delivery


@dataclass(frozen=True)
class RetryableFailure:
    """A try that failed and is worth another: the retry policy decides when, and the kind whether it counts."""

    kind: FailureKind  # SYSTEMIC counts no try; PER_MESSAGE counts one
    reason: str  # a fixed code and status, never the provider's text
    state: str | None = None  # the pipeline state to show, for a systemic failure


class Status(Protocol):
    """Where an intent's state shows on the console (order-intake 2.design.md "Failures and the status line")."""

    def set(self, state: str) -> None: ...
    def tick(self) -> None: ...


class OrderIntent[Case, Answer, Checked](Protocol):
    name: str  # "zalo" or "voice": the channel it serves, the model span's agent and the log's
    version: int  # raised on any change to guards, prompt, answer type, checks or resolver (ADR-0019 rule 10)
    status: Status

    # --- the event ----------------------------------------------------------------------------------------------------
    def open(self, delivery: Delivery) -> Case:
        """The event's data as this intent's case. Raises ValueError when the event is not well formed."""
        ...

    def invalid(self) -> Outcome: ...
    def deadline(self, case: Case) -> float | None:
        """The Unix time by which the event must be settled, or None."""
        ...

    def admit(self, case: Case) -> Outcome | None:
        """An event that is not handled at all, on any try."""
        ...

    # --- understand: guard, ask, check, resolve -----------------------------------------------------------------------
    def guard(self, case: Case) -> Order | Outcome | None:
        """Decided before the model: rejected text never reaches it. A rejected input may still make a line without
        the model (the `zalo` intent's unclear note, spec preorder 2.6), or settle with an outcome."""
        ...

    def ask(self, case: Case, timeout: float | None) -> Answer:
        """The one model call. Raises ModelUnavailable, ModelTimeout or ModelInvalid."""
        ...

    def check(self, case: Case, answer: Answer) -> Checked | Outcome:
        """Code checks of the answer; never a runtime validator that asks again. May raise ModelInvalid."""
        ...

    def resolve(self, case: Case, checked: Checked) -> Order | Outcome:
        """One line from the checked answer and the event's own data."""
        ...

    # --- after the write ----------------------------------------------------------------------------------------------
    def fallback(self, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed) -> Order | None:
        """The one other line that may be sent under the same key, or None."""
        ...

    def concluded(self, case: Case, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed) -> Outcome:
        """The outcome of a `POST` that got a final answer (stored, not applied, or refused for good)."""
        ...

    # --- failures -----------------------------------------------------------------------------------------------------
    def model_failed(self, case: Case, error: Exception) -> RetryableFailure | Outcome: ...
    def send_failed(self, result: PublishFailed) -> RetryableFailure: ...
    def crashed(self, case: Case, stage: str, sent: bool, error: Exception) -> RetryableFailure | Outcome | None:
        """A bug while handling ("read" or "send"). None lets it escape: an unclean exit, which counts a try."""
        ...

    def expired(self, case: Case, sent: bool, reason: str) -> Outcome:
        """The deadline leaves no time. Only for an intent with a deadline."""
        ...

    def given_up(self, sent: bool, reason: str) -> Outcome:
        """The `retry_cap` outcome of an input given up after its last try, with the channel's answer if it has one.
        `sent`: a line went out with no final answer. It is built without the event's data: an input that crashes the
        Assistant must not do so for ever."""
        ...

    # --- what it records ----------------------------------------------------------------------------------------------
    def retry_event(self, failure: RetryableFailure) -> str | None:
        """The log event name of a retry, or None to log nothing."""
        ...

    def settled(self, case: Case | None, d: Delivery, order: Order | None, outcome: Outcome) -> None:
        """After the queue stored the outcome: the intent's own log lines and state."""
        ...


AnyIntent = OrderIntent[Any, Any, Any]

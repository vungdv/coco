"""The intent record: everything about one channel's inputs that the Order Assistant does not decide itself
(ADR-0019 "Intents"; order-intake 2.design.md "Intents").

Code picks the intent from the event's `source` alone. The worker runs an intent's steps in this order, for every
channel: open, get_request, the one model call, plan, then send the line once, conclude. An intent only decides: it
never calls the model or writes to the Order API or the queue, the worker does. A new channel adds an adapter and an
intent, and changes nothing in the worker.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel

from assistant.contracts.outcome import Outcome
from assistant.events import FailureKind, Order, OrderNotApplied, OrderPublished, PublishFailed
from assistant.intake_queue import CloudEvent
from assistant.shared.model_adapter import AnswerModel, ModelQuery


@dataclass(frozen=True)
class RetryableFailure:
    """A try that failed and is worth another: the retry policy decides when, and the kind whether it counts."""

    kind: FailureKind  # SYSTEMIC counts no try; PER_MESSAGE counts one
    reason: str  # a fixed code and status, never the provider's text
    state: str | None = None  # the pipeline state to show, for a systemic failure


@dataclass(frozen=True)
class ModelRequest[A: BaseModel]:
    """The one question an intent wants the model asked. The worker asks it, with no tools and the time left."""

    query: ModelQuery[A]
    instructions: str = field(repr=False)
    prompt: str = field(repr=False)  # holds the message or the transcript: never logged (NFR-3)


class Status(Protocol):
    """Where an intent's state shows on the console (order-intake 2.design.md "Failures and the status line")."""

    def set(self, state: str) -> None: ...
    def tick(self) -> None: ...


class OrderIntent[Case, Answer: BaseModel](Protocol):
    name: str  # "zalo" or "voice": the channel it serves, the model span's agent and the log's
    event_type: str  # the CloudEvents `type` it handles: how the worker picks the intent for an event
    version: int  # raised on any change to guards, prompt, answer type, checks or resolver (ADR-0019 rule 10)
    status: Status
    model: AnswerModel  # this channel's own model settings; only the worker's steps call it

    # --- the event ----------------------------------------------------------------------------------------------------
    def open(self, event: CloudEvent) -> Case:
        """The event's data as this intent's case. Raises ValueError when the event is not well formed."""
        ...

    def invalid(self) -> Outcome: ...
    def deadline(self, case: Case) -> float | None:
        """The Unix time by which the event must be settled, or None."""
        ...

    # --- understand ---------------------------------------------------------------------------------------------------
    def get_request(self, case: Case) -> ModelRequest[Answer] | Order | Outcome:
        """What to ask the model, after the checks that need no model. An event that is not handled at all settles
        with an outcome, and rejected text never reaches the model: it settles with an outcome or still makes a line
        (the `zalo` intent's unclear note, spec preorder 2.6)."""
        ...

    def plan(self, case: Case, answer: Answer) -> Order | Outcome:
        """Code checks of the answer, then one line from it and the event's own data; never a runtime validator that
        asks again. Writes nothing. May raise ModelInvalid."""
        ...

    # --- after the write ----------------------------------------------------------------------------------------------
    def conclude(self, case: Case, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed) -> Outcome:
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

    def settled(self, case: Case | None, d: CloudEvent, order: Order | None, outcome: Outcome) -> None:
        """After the queue stored the outcome: the intent's own log lines and state."""
        ...


AnyIntent = OrderIntent[Any, Any]

"""The intent record: everything about one channel's inputs that the Order Assistant does not decide itself
(ADR-0019 "Intents"; order-intake 2.design.md "Intents").

The worker picks the intent from the event's `type` (`event_type`). It runs an intent's steps in this order, for every
channel: open, deadline, get_request, the one model call, plan, then send the line once, conclude. An intent only
decides: it never calls the model or writes to the Order API or the queue, the worker does. It holds no model, and
knows only what to ask and what came back (`contracts/model.py`, ADR-0034). A new channel adds an adapter and an
intent, and changes nothing in the worker.

The worker and the intent talk in four kinds of answer, and nothing else:

- a *value* to go on with: a case, a model request, a line;
- an `Outcome`, which ends the event;
- a `RetryableFailure`, which asks for another try (the retry policy, not the intent, decides when);
- `None` from `crashed`, which lets the error escape.

Every failure hook answers with the second or third kind, so the worker never reads an error.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from assistant.contracts.model import ModelRequest, ModelResponse
from assistant.contracts.outcome import Outcome
from assistant.events import FailureKind, Order, OrderNotApplied, OrderPublished, PublishFailed
from assistant.intake_queue import CloudEvent


@dataclass(frozen=True)
class RetryableFailure:
    """A try that failed and is worth another: the retry policy decides when, and the kind whether it counts."""

    kind: FailureKind  # SYSTEMIC counts no try; PER_MESSAGE counts one
    reason: str  # a fixed code and status, never the provider's text
    state: str | None = None  # the pipeline state to show, for a systemic failure


class Stage(StrEnum):
    """Where in the worker's steps an error was raised (the `stage` of `OrderIntent.crashed`)."""

    READ = "read"  # `get_request`, the model call or `plan`
    SEND = "send"  # the Order API call
    WORKER = "worker"  # any other step, such as `conclude`


class Status(Protocol):
    """Where an intent's state is kept (order-intake 2.design.md "Failures and the pipeline state")."""

    def set(self, state: str) -> None: ...


class OrderIntent[Case](Protocol):
    name: str  # "zalo" or "voice": the channel it serves, its model's key, and its name in spans and logs
    event_type: str  # the CloudEvents `type` it handles: how the worker picks the intent for an event
    version: int  # raised on any change to guards, prompt, answer type, checks or resolver (ADR-0019 rule 10)
    status: Status

    # --- the event ----------------------------------------------------------------------------------------------------
    def open(self, event: CloudEvent) -> Case:
        """The event's data as this intent's case. Raises ValueError when the event is not well formed."""
        ...

    def invalid(self) -> Outcome:
        """The outcome of an event whose `open` raised ValueError."""
        ...

    def deadline(self, case: Case) -> float | None:
        """The Unix time by which the event must be settled, or None. Asked before a stored line is looked up, so a
        line stored by an earlier try is held to the same deadline."""
        ...

    # --- understand ---------------------------------------------------------------------------------------------------
    def get_request(self, case: Case) -> ModelRequest | Order | Outcome:
        """What to ask the model, after the checks that need no model. An event that is not handled at all settles
        with an outcome, and rejected text never reaches the model: it settles with an outcome or still makes a line
        (the `zalo` intent's unclear note, spec preorder 2.6)."""
        ...

    def plan(self, case: Case, response: ModelResponse) -> Order | Outcome:
        """Code checks of the model's answer, then one line from it and the event's own data; never a runtime
        validator that asks again. Writes nothing. May raise ModelInvalid."""
        ...

    # --- after the write ----------------------------------------------------------------------------------------------
    def conclude(self, case: Case, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed) -> Outcome:
        """The outcome of a `POST` that got a final answer (stored, not applied, or refused for good)."""
        ...

    # --- failures -----------------------------------------------------------------------------------------------------
    def model_failed(self, case: Case, error: Exception) -> RetryableFailure | Outcome: ...
    def send_failed(self, result: PublishFailed) -> RetryableFailure: ...
    def crashed(self, case: Case, stage: Stage, sent: bool, error: Exception) -> RetryableFailure | Outcome | None:
        """A bug while handling the event, after `open` gave a case. `sent`: a line was stored and may have gone out.
        None lets the error escape: an unclean exit, after which the queue gives the event again at the next start."""
        ...

    def expired(self, case: Case, sent: bool, reason: str) -> Outcome:
        """The deadline leaves no time. Only for an intent with a deadline."""
        ...

    def given_up(self, sent: bool, reason: str) -> Outcome:
        """The outcome (`retry_cap`) of an input given up after its last try, with the channel's answer if it has one.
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


AnyIntent = OrderIntent[Any]

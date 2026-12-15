"""The `voice` intent: the chef's spoken command, trusted staff (ADR-0019 "Intents"; order-intake 2.design.md
"Intents").

The model sees the transcript only; the day's orders stay in code. The customer is the spoken name, matched against
the claim's orders. Ops: add, reduce, set (a total), cancel, delete. A total with nothing open falls back to an add
under the same key (V8). The command has a deadline under the claim's lease; a line sent with no final answer by then
is `result_unknown` (order-intake 3.8). `next_open_order` is never sent.
"""

from __future__ import annotations

import logging
from typing import Any

from zalo_order_assistant.contracts.outcome import Outcome
from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.contracts.voice_command import CHANNEL, RESULT_UNKNOWN, to_command
from zalo_order_assistant.events import (
    VN_TZ,
    FailureKind,
    Op,
    Order,
    OrderNotApplied,
    OrderPublished,
    PipelineState,
    PublishFailed,
)
from zalo_order_assistant.intake_queue import Delivery
from zalo_order_assistant.order_assistant.intent import RetryableFailure, Status
from zalo_order_assistant.order_assistant.outcomes import done, failed
from zalo_order_assistant.order_assistant.voice.case import VoiceCase
from zalo_order_assistant.order_assistant.voice.checks import NOT_UNDERSTOOD, check
from zalo_order_assistant.order_assistant.voice.guards import guard
from zalo_order_assistant.order_assistant.voice.names import resolve_customer
from zalo_order_assistant.order_assistant.voice.prompt import (
    SYSTEM_PROMPT,
    VOICE_QUERY,
    VoiceAnswer,
    parse_answer,
    user_prompt,
)
from zalo_order_assistant.order_assistant.voice.resolve import add_instead, done_result, plan
from zalo_order_assistant.order_assistant.voice.types import Parsed, VoiceRejection
from zalo_order_assistant.shared.model_adapter import AnswerModel, ModelInvalid, ModelTimeout, ModelUnavailable
from zalo_order_assistant.shared.trace_context import trace_id

log = logging.getLogger(__name__)

IDEMPOTENCY_CONFLICT = "idempotency_conflict"
ASSISTANT_ERROR = "assistant_error"


class VoiceIntent:
    name = CHANNEL
    version = 1

    def __init__(self, model: AnswerModel, status: Status) -> None:
        self.model, self.status = model, status

    def open(self, delivery: Delivery) -> VoiceCase:
        return VoiceCase(*to_command(delivery.event), traceparent=delivery.event.traceparent)

    def invalid(self) -> Outcome:
        return _failed(VoiceRejection(ASSISTANT_ERROR, "invalid event"))

    def deadline(self, case: VoiceCase) -> float | None:
        return case.deadline

    def admit(self, case: VoiceCase) -> Outcome | None:
        return None

    def guard(self, case: VoiceCase) -> Outcome | None:
        rejected = guard(case.command.transcript)
        return _failed(rejected) if rejected else None

    def ask(self, case: VoiceCase, timeout: float | None) -> VoiceAnswer:
        transcript = case.command.transcript.strip()
        return self.model.ask(VOICE_QUERY, SYSTEM_PROMPT, user_prompt(transcript), timeout=timeout)

    def check(self, case: VoiceCase, answer: VoiceAnswer) -> Parsed | Outcome:
        read = parse_answer(answer.model_dump(exclude_unset=True))
        if isinstance(read, str):  # not a command, for the reason the model gives
            return _failed(VoiceRejection(NOT_UNDERSTOOD, read))
        command = case.command
        checked = check(
            read, command.transcript.strip(), command.delivery_date, command.created_at.astimezone(VN_TZ).date()
        )
        return _failed(checked) if isinstance(checked, VoiceRejection) else checked

    def resolve(self, case: VoiceCase, checked: Parsed) -> Order | Outcome:
        order = plan(case.command, checked, resolve_customer(checked.customer, case.command.orders))
        return _failed(order) if isinstance(order, VoiceRejection) else order

    def fallback(self, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed) -> Order | None:
        """V8: a total with nothing open, or a replay of a run that already fell back (the key holds that add), is
        an add under the same key."""
        replayed = isinstance(result, PublishFailed) and result.reason == IDEMPOTENCY_CONFLICT
        if order.op is Op.SET and (isinstance(result, OrderNotApplied) or replayed):
            return add_instead(order)
        return None

    def concluded(
        self, case: VoiceCase, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed
    ) -> Outcome:
        self.status.set(PipelineState.OK)
        if isinstance(result, OrderPublished):
            body = result.body or {}
            return done(str(body.get("id")) if body.get("id") else None, done_result(body))
        if isinstance(result, OrderNotApplied):
            return _failed(VoiceRejection("no_open_order"))
        return _failed(VoiceRejection("order_api_error", f"{result.status} {result.reason}"))

    def model_failed(self, case: VoiceCase, error: Exception) -> RetryableFailure | Outcome:
        if isinstance(error, ModelUnavailable):
            return RetryableFailure(FailureKind.SYSTEMIC, "model unavailable", PipelineState.EXTRACTOR_UNAVAILABLE)
        if isinstance(error, ModelTimeout):
            return RetryableFailure(FailureKind.PER_MESSAGE, "model timeout")
        assert isinstance(error, ModelInvalid)
        return _failed(VoiceRejection(NOT_UNDERSTOOD, "invalid output"))

    def send_failed(self, result: PublishFailed) -> RetryableFailure:
        return RetryableFailure(
            FailureKind.SYSTEMIC,
            f"publisher {result.status or result.reason}",
            PipelineState.for_publisher(result.status),
        )

    def crashed(self, case: VoiceCase, stage: str, sent: bool, error: Exception) -> Outcome:
        """A bug must not leave the chef on "working" (V9)."""
        log.error(
            "voice_crashed id=%s error_type=%s trace_id=%s",
            case.command.id,
            type(error).__name__,
            trace_id(case.traceparent),
        )
        return self.expired(case, sent, "crash")

    def expired(self, case: VoiceCase, sent: bool, reason: str) -> Outcome:
        """`result_unknown` if a line went out with no final answer, else an assistant error."""
        if sent:
            return failed(RESULT_UNKNOWN, {"error": RESULT_UNKNOWN, "detail": reason})
        return _failed(VoiceRejection(ASSISTANT_ERROR, reason))

    def given_up(self, sent: bool, reason: str) -> Outcome:
        return Outcome(OutcomeStatus.RETRY_CAP, reason, None, given_up(sent, reason))

    def retry_event(self, failure: RetryableFailure) -> str | None:
        return "voice_retry"

    def settled(self, case: VoiceCase | None, d: Delivery, order: Order | None, outcome: Outcome) -> None:
        pass  # the worker's `event_settled` line records the decision; the voice adapter answers the board


def given_up(sent: bool, reason: str) -> dict[str, Any]:
    """The answer for a command the Assistant gave up on: its last try failed, or was cut off."""
    if sent:  # a POST whose answer never came: the line may be stored (order-intake 3.8)
        return {"error": RESULT_UNKNOWN}
    return {"error": ASSISTANT_ERROR, "detail": reason}


def _failed(why: VoiceRejection) -> Outcome:
    return failed(why.error, why.result())

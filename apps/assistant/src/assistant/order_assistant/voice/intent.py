"""The `voice` intent: the chef's spoken command, trusted staff (ADR-0019 "Intents"; order-intake 2.design.md
"Intents").

The model sees the transcript only; the day's orders stay in code. The customer is the spoken name, matched against
the claim's orders. Ops: add, reduce, set (a total), cancel, delete. A total of 1 or more carries
`on_no_open_order: add`, so the ledger opens the order in the same write when nothing is open (V8). The command has a
deadline under the claim's lease; a line sent with no final answer by then is `result_unknown` (order-intake 3.8).
`next_open_order` is never sent.
"""

from __future__ import annotations

import logging
from typing import Any

from assistant.contracts.outcome import Outcome
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.contracts.voice_command import CHANNEL, COMMAND_V1, RESULT_UNKNOWN, to_command
from assistant.events import (
    VN_TZ,
    FailureKind,
    Order,
    OrderNotApplied,
    OrderPublished,
    PipelineState,
    PublishFailed,
)
from assistant.intake_queue import CloudEvent
from assistant.order_assistant.intent import ModelRequest, RetryableFailure, Status
from assistant.order_assistant.outcomes import done, failed
from assistant.order_assistant.voice.case import VoiceCase
from assistant.order_assistant.voice.checks import NOT_UNDERSTOOD, check
from assistant.order_assistant.voice.guards import guard
from assistant.order_assistant.voice.names import resolve_customer
from assistant.order_assistant.voice.prompt import (
    SYSTEM_PROMPT,
    VOICE_QUERY,
    VoiceAnswer,
    parse_answer,
    user_prompt,
)
from assistant.order_assistant.voice.resolve import done_result
from assistant.order_assistant.voice.resolve import plan as order_for
from assistant.order_assistant.voice.types import VoiceRejection
from assistant.shared.model_adapter import AnswerModel, ModelInvalid, ModelTimeout, ModelUnavailable
from assistant.shared.trace_context import trace_id

log = logging.getLogger(__name__)

ASSISTANT_ERROR = "assistant_error"


class VoiceIntent:
    name = CHANNEL
    event_type = COMMAND_V1
    version = 2  # 2: the ledger takes a total's fallback (V8)

    def __init__(self, model: AnswerModel, status: Status) -> None:
        self.model, self.status = model, status

    def open(self, event: CloudEvent) -> VoiceCase:
        return VoiceCase(*to_command(event), traceparent=event.traceparent)

    def invalid(self) -> Outcome:
        return _failed(VoiceRejection(ASSISTANT_ERROR, "invalid event"))

    def deadline(self, case: VoiceCase) -> float | None:
        return case.deadline

    def get_request(self, case: VoiceCase) -> ModelRequest[VoiceAnswer] | Outcome:
        if rejected := guard(case.command.transcript):
            return _failed(rejected)
        return ModelRequest(VOICE_QUERY, SYSTEM_PROMPT, user_prompt(case.command.transcript.strip()))

    def plan(self, case: VoiceCase, answer: VoiceAnswer) -> Order | Outcome:
        read = parse_answer(answer.model_dump(exclude_unset=True))
        if isinstance(read, str):  # not a command, for the reason the model gives
            return _failed(VoiceRejection(NOT_UNDERSTOOD, read))
        command = case.command
        checked = check(
            read, command.transcript.strip(), command.delivery_date, command.created_at.astimezone(VN_TZ).date()
        )
        if isinstance(checked, VoiceRejection):
            return _failed(checked)
        order = order_for(command, checked, resolve_customer(checked.customer, command.orders))
        return _failed(order) if isinstance(order, VoiceRejection) else order

    def conclude(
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

    def settled(self, case: VoiceCase | None, d: CloudEvent, order: Order | None, outcome: Outcome) -> None:
        pass  # the worker's `event_settled` line records the decision; the voice adapter answers the board


def given_up(sent: bool, reason: str) -> dict[str, Any]:
    """The answer for a command the Assistant gave up on: its last try failed, or was cut off."""
    if sent:  # a POST whose answer never came: the line may be stored (order-intake 3.8)
        return {"error": RESULT_UNKNOWN}
    return {"error": ASSISTANT_ERROR, "detail": reason}


def _failed(why: VoiceRejection) -> Outcome:
    return failed(why.error, why.result())

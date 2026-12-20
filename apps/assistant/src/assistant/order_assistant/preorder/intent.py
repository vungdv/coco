"""The pre-order intent: a customer's message, untrusted text (ADR-0019 "Intents"; order-intake 2.design.md "Intents").

The model sees the text and its day, never the sender or any order. The customer of the line is the event's `subject`.
Ops: add, reduce, set, cancel, note. Every message of a customer becomes one line (spec preorder 2.6): one that is not
clear enough to be a valid line is a note (no portions), and every note opens the customer's order when none is open
(order-ledger 4.4). A customer's change carries `on_no_open_order: note`, so the ledger stores such a note in the same
write when nothing is open. No deadline. `next_open_order` is not sent yet (preorder task 10).
"""

from __future__ import annotations

import logging

from assistant.contracts.model import (
    Message,
    ModelInvalid,
    ModelRequest,
    ModelResponse,
    ModelTimeout,
    ModelUnavailable,
)
from assistant.contracts.outcome import Outcome
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.contracts.zalo_message import CHANNEL, MESSAGE_V1, to_message
from assistant.events import (
    FailureKind,
    Order,
    OrderNotApplied,
    OrderPublished,
    PipelineState,
    PublishFailed,
)
from assistant.intake_queue import CloudEvent
from assistant.order_assistant.intent import RetryableFailure, Stage, Status
from assistant.order_assistant.outcomes import done, failed, not_applied, skipped
from assistant.order_assistant.preorder.case import PreorderCase
from assistant.order_assistant.preorder.checks import Checked, check
from assistant.order_assistant.preorder.guards import guard
from assistant.order_assistant.preorder.prompt import ANSWER_FORMAT, system_prompt, user_prompt
from assistant.order_assistant.preorder.resolve import resolve
from assistant.shared.trace_context import trace_id

log = logging.getLogger(__name__)

INVALID_EVENT = "invalid event"


class PreorderIntent:
    name = CHANNEL
    event_type = MESSAGE_V1
    # 2: an unclear message is a note that opens the order (2.6); 3: the ledger takes the fallback (4.9)
    version = 4  # 4: a "reduce" of "hủy" with no number is a cancel (4.4)

    def __init__(self, status: Status, *, include_own_messages: bool = False, max_days_ahead: int = 31) -> None:
        self.status = status
        self.include_own_messages, self.max_days_ahead = include_own_messages, max_days_ahead

    def open(self, event: CloudEvent) -> PreorderCase:
        return PreorderCase.of(to_message(event))

    def invalid(self) -> Outcome:
        return failed(INVALID_EVENT)

    def deadline(self, case: PreorderCase) -> float | None:
        return None

    def get_request(self, case: PreorderCase) -> ModelRequest | Order | Outcome:
        if case.message.is_self and not self.include_own_messages:
            return skipped("own message")
        if not case.message.sender.strip():
            return skipped("no sender name")
        rejected = guard(case, self.max_days_ahead)  # sets `case.day`, so it comes before the prompt
        if isinstance(rejected, Checked):
            return resolve(case, rejected)
        if rejected is not None:
            return rejected
        return ModelRequest(
            self.name,
            system_prompt(case.created, case.day),
            (Message("user", user_prompt(case.message.text)),),
            ANSWER_FORMAT,
        )

    def plan(self, case: PreorderCase, response: ModelResponse) -> Order | Outcome:
        return resolve(case, check(response.answer, case.message.text, case.message.key))

    def conclude(
        self, case: PreorderCase, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed
    ) -> Outcome:
        if isinstance(result, OrderPublished):
            _log_fallback(order, result.body)
            order_id = result.body.get("id") if isinstance(result.body, dict) else None
            return done(order_id if isinstance(order_id, str) else None)
        if isinstance(result, OrderNotApplied):
            return not_applied(result.reason)
        return failed(_publisher_reason(result))

    def model_failed(self, case: PreorderCase, error: Exception) -> RetryableFailure | Outcome:
        key = case.message.key
        if isinstance(error, ModelUnavailable):
            log.warning("extract_failed key=%s kind=SYSTEMIC reason=%s", key, error)
            return RetryableFailure(FailureKind.SYSTEMIC, f"extractor: {error}", PipelineState.EXTRACTOR_UNAVAILABLE)
        if isinstance(error, ModelTimeout):
            log.warning("extract_failed key=%s kind=PER_MESSAGE reason=%s", key, error)
            return RetryableFailure(FailureKind.PER_MESSAGE, f"extractor: {error}")
        assert isinstance(error, ModelInvalid)
        log.warning("extract_failed key=%s kind=PERMANENT reason=%s", key, error)
        return failed(f"extractor: invalid output: {error}")

    def send_failed(self, result: PublishFailed) -> RetryableFailure:
        return RetryableFailure(
            FailureKind.SYSTEMIC, _publisher_reason(result), PipelineState.for_publisher(result.status)
        )

    def crashed(self, case: PreorderCase, stage: Stage, sent: bool, error: Exception) -> RetryableFailure | None:
        """A bug must not lose the message: reading it counts a try; sending its line is retried like an outage."""
        name, key = type(error).__name__, case.message.key
        if stage is Stage.READ:
            log.error("extractor_crashed key=%s error_type=%s", key, name, exc_info=error)
            return RetryableFailure(FailureKind.PER_MESSAGE, f"extractor: crash {name}")
        if stage is Stage.SEND:
            log.error("publisher_crashed key=%s error_type=%s", key, name, exc_info=error)
            return RetryableFailure(
                FailureKind.SYSTEMIC, f"publisher network: {name}", PipelineState.PUBLISHER_UNAVAILABLE
            )
        return None

    def expired(self, case: PreorderCase, sent: bool, reason: str) -> Outcome:
        raise AssertionError("a Zalo message has no deadline")

    def given_up(self, sent: bool, reason: str) -> Outcome:
        return Outcome(OutcomeStatus.RETRY_CAP, reason)

    def retry_event(self, failure: RetryableFailure) -> str | None:
        return "message_retry" if failure.kind is FailureKind.PER_MESSAGE else None

    def settled(self, case: PreorderCase | None, d: CloudEvent, order: Order | None, outcome: Outcome) -> None:
        trace, key = trace_id(d.traceparent), d.id
        if outcome.status == OutcomeStatus.SKIPPED:
            log.info("message_skipped key=%s reason=%s", key, outcome.reason)
        elif outcome.status == OutcomeStatus.FAILED:
            log.warning("message_failed key=%s kind=PERMANENT reason=%s trace_id=%s", key, outcome.reason, trace)
        elif outcome.status == OutcomeStatus.RETRY_CAP:
            log.warning("message_failed key=%s kind=PER_MESSAGE: giving up trace_id=%s", key, trace)
        elif outcome.status == OutcomeStatus.NOT_APPLIED:
            log.warning(
                "order_not_applied key=%s op=%s date=%s reason=%s trace_id=%s",
                key,
                order.op.value if order else "?",
                order.date if order else "?",
                outcome.reason,
                trace,
            )
        if case is not None and outcome.status != OutcomeStatus.SKIPPED:
            m = case.message
            if not m.is_self and not m.sender_id:  # keyed by name: a weaker guard, so it is counted
                log.info("sender_id_missing channel=%s key=%s trace_id=%s", CHANNEL, key, trace)
        self.status.set(PipelineState.OK)


def _log_fallback(order: Order, body: dict | None) -> None:
    """The ledger found nothing open and stored the message as a note (spec preorder 4.9)."""
    line = body.get("line") if isinstance(body, dict) else None
    if isinstance(line, dict) and line.get("requested_op") not in (None, line.get("op")):
        log.info("order_unclear key=%s reason=no_open_order op=%s", order.key, order.op.value)


def _publisher_reason(result: PublishFailed) -> str:
    detail = f"publisher {result.status if result.status is not None else 'network'}"
    return detail + (f": {result.reason}" if result.reason else "")

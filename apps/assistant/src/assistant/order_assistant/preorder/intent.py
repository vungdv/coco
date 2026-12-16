"""The pre-order intent: a customer's message, untrusted text (ADR-0019 "Intents"; order-intake 2.design.md "Intents").

The model sees the text and its day, never the sender or any order. The customer of the line is the event's `subject`.
Ops: add, reduce, set, cancel, note. Every message of a customer becomes one line (spec preorder 2.6): one that is not
clear enough to be a valid line is a note (no portions), and every note opens the customer's order when none is open
(order-ledger 4.4). A change the ledger finds nothing open for is sent again, under the same key, as such a note (the
fallback). No deadline. `next_open_order` is not sent yet (preorder task 10).
"""

from __future__ import annotations

import logging
from dataclasses import replace

from assistant.contracts.outcome import Outcome
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.contracts.zalo_message import CHANNEL, to_message
from assistant.events import (
    FailureKind,
    Op,
    Order,
    OrderNotApplied,
    OrderPublished,
    PipelineState,
    PublishFailed,
)
from assistant.intake_queue import Delivery
from assistant.order_assistant.intent import RetryableFailure, Status
from assistant.order_assistant.outcomes import done, failed, not_applied, skipped
from assistant.order_assistant.preorder.case import PreorderCase
from assistant.order_assistant.preorder.checks import Checked, check
from assistant.order_assistant.preorder.guards import guard
from assistant.order_assistant.preorder.prompt import PREORDER_QUERY, PreorderAnswer, system_prompt, user_prompt
from assistant.order_assistant.preorder.resolve import resolve
from assistant.shared.model_adapter import AnswerModel, ModelInvalid, ModelTimeout, ModelUnavailable
from assistant.shared.trace_context import trace_id

log = logging.getLogger(__name__)

INVALID_EVENT = "invalid event"


class PreorderIntent:
    name = CHANNEL
    version = 2  # 2: an unclear message is a note that opens the order, never dropped (spec preorder 2.6)

    def __init__(
        self, model: AnswerModel, status: Status, *, include_own_messages: bool = False, max_days_ahead: int = 31
    ) -> None:
        self.model, self.status = model, status
        self.include_own_messages, self.max_days_ahead = include_own_messages, max_days_ahead

    def open(self, delivery: Delivery) -> PreorderCase:
        return PreorderCase.of(to_message(delivery.event))

    def invalid(self) -> Outcome:
        return failed(INVALID_EVENT)

    def deadline(self, case: PreorderCase) -> float | None:
        return None

    def admit(self, case: PreorderCase) -> Outcome | None:
        if case.message.is_self and not self.include_own_messages:
            return skipped("own message")
        if not case.message.sender.strip():
            return skipped("no sender name")
        return None

    def guard(self, case: PreorderCase) -> Order | Outcome | None:
        rejected = guard(case, self.max_days_ahead)
        return self.resolve(case, rejected) if isinstance(rejected, Checked) else rejected

    def ask(self, case: PreorderCase, timeout: float | None) -> PreorderAnswer:
        return self.model.ask(
            PREORDER_QUERY, system_prompt(case.created, case.day), user_prompt(case.message.text), timeout=timeout
        )

    def check(self, case: PreorderCase, answer: PreorderAnswer) -> Checked:
        return check(answer, case.message.text, case.message.key)

    def resolve(self, case: PreorderCase, checked: Checked) -> Order | Outcome:
        return resolve(case, checked)

    def fallback(self, order: Order, result: object) -> Order | None:
        """A change with nothing open to apply it to (spec preorder 4.9) is sent again as a note that opens the order,
        so the message still reaches the kitchen (2.6). The ledger stored nothing under the key, so the key is reused.
        A note is never sent again: a customer's opens the order itself. The shop's own line never opens an order
        (5.5), so it has no fallback."""
        if not isinstance(result, OrderNotApplied) or order.op is Op.NOTE or not order.opens_order:
            return None
        log.info("order_unclear key=%s reason=%s op=%s", order.key, result.reason, order.op.value)
        return replace(order, op=Op.NOTE, qty=None, unclear=result.reason)

    def concluded(
        self, case: PreorderCase, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed
    ) -> Outcome:
        if isinstance(result, OrderPublished):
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

    def crashed(self, case: PreorderCase, stage: str, sent: bool, error: Exception) -> RetryableFailure | None:
        """A bug must not lose the message: reading it counts a try; sending its line is retried like an outage."""
        name, key = type(error).__name__, case.message.key
        if stage == "read":
            log.error("extractor_crashed key=%s error_type=%s", key, name, exc_info=error)
            return RetryableFailure(FailureKind.PER_MESSAGE, f"extractor: crash {name}")
        if stage == "send":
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

    def settled(self, case: PreorderCase | None, d: Delivery, order: Order | None, outcome: Outcome) -> None:
        trace, key = trace_id(d.event.traceparent), d.event.id
        if outcome.status == OutcomeStatus.SKIPPED:
            log.info("message_skipped key=%s reason=%s", key, outcome.reason)
        elif outcome.status == OutcomeStatus.FAILED:
            log.warning("message_failed key=%s kind=PERMANENT reason=%s trace_id=%s", key, outcome.reason, trace)
        elif outcome.status == OutcomeStatus.RETRY_CAP:
            log.warning(
                "message_failed key=%s kind=PER_MESSAGE attempts=%d: giving up trace_id=%s", key, d.attempts, trace
            )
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


def _publisher_reason(result: PublishFailed) -> str:
    detail = f"publisher {result.status if result.status is not None else 'network'}"
    return detail + (f": {result.reason}" if result.reason else "")

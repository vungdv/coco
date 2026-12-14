"""The `zalo` intent: a customer's message, untrusted text (ADR-0019 "Intents"; order-intake 2.design.md "Intents").

The model sees the text and its day, never the sender or any order. The customer of the line is the event's `subject`.
Ops: add, reduce, set, cancel, note. No deadline and no fallback: a change with nothing open is recorded
`not_applied` (spec zalo-intake 4.9). `next_open_order` is not sent yet (zalo-intake task 10).
"""

from __future__ import annotations

import logging

from zalo_order_assistant.channels.zalo.event import CHANNEL, to_message
from zalo_order_assistant.events import (
    FailureKind,
    Order,
    OrderNotApplied,
    OrderPublished,
    PipelineState,
    PublishFailed,
)
from zalo_order_assistant.intake_queue.port import DEAD_LETTER, Outcome, Record
from zalo_order_assistant.order_assistant.intent import RetryableFailure, Status
from zalo_order_assistant.order_assistant.outcomes import (
    FAILED,
    NOT_APPLIED,
    SKIPPED,
    done,
    failed,
    not_applied,
    skipped,
)
from zalo_order_assistant.order_assistant.zalo.case import ZaloCase
from zalo_order_assistant.order_assistant.zalo.checks import Checked, check
from zalo_order_assistant.order_assistant.zalo.guards import guard
from zalo_order_assistant.order_assistant.zalo.prompt import ZALO_QUERY, ZaloAnswer, system_prompt, user_prompt
from zalo_order_assistant.order_assistant.zalo.resolve import resolve
from zalo_order_assistant.shared.model_adapter import AnswerModel, ModelInvalid, ModelTimeout, ModelUnavailable
from zalo_order_assistant.shared.trace_context import trace_id

log = logging.getLogger(__name__)

INVALID_EVENT = "invalid event"


class ZaloIntent:
    name = CHANNEL
    version = 1

    def __init__(
        self, model: AnswerModel, status: Status, *, include_own_messages: bool = False, max_days_ahead: int = 31
    ) -> None:
        self.model, self.status = model, status
        self.include_own_messages, self.max_days_ahead = include_own_messages, max_days_ahead

    def open(self, rec: Record) -> ZaloCase:
        return ZaloCase(to_message(rec.event))

    def invalid(self) -> Outcome:
        return failed(INVALID_EVENT)

    def deadline(self, case: ZaloCase) -> float | None:
        return None

    def admit(self, case: ZaloCase) -> Outcome | None:
        if case.message.is_self and not self.include_own_messages:
            return skipped("own message")
        if not case.message.sender.strip():
            return skipped("no sender name")
        return None

    def guard(self, case: ZaloCase) -> Outcome | None:
        return guard(case, self.max_days_ahead)

    def ask(self, case: ZaloCase, timeout: float | None) -> ZaloAnswer:
        assert case.created is not None, "the guards run first"
        return self.model.ask(
            ZALO_QUERY, system_prompt(case.created, case.day), user_prompt(case.message.text), timeout=timeout
        )

    def check(self, case: ZaloCase, answer: ZaloAnswer) -> Checked | Outcome:
        return check(answer, case.message.text, case.message.key)

    def resolve(self, case: ZaloCase, checked: Checked) -> Order | Outcome:
        return resolve(case, checked)

    def fallback(self, order: Order, result: object) -> Order | None:
        return None

    def concluded(
        self, case: ZaloCase, order: Order, result: OrderPublished | OrderNotApplied | PublishFailed
    ) -> Outcome:
        if isinstance(result, OrderPublished):
            order_id = result.body.get("id") if isinstance(result.body, dict) else None
            return done(order_id if isinstance(order_id, str) else None)
        if isinstance(result, OrderNotApplied):
            return not_applied(result.reason)
        return failed(_publisher_reason(result))

    def model_failed(self, case: ZaloCase, error: Exception) -> RetryableFailure | Outcome:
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
        state = (
            PipelineState.PUBLISHER_UNAUTHORIZED if result.status in (401, 403) else PipelineState.PUBLISHER_UNAVAILABLE
        )
        return RetryableFailure(FailureKind.SYSTEMIC, _publisher_reason(result), state)

    def crashed(self, case: ZaloCase, stage: str, sent: bool, error: Exception) -> RetryableFailure | None:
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

    def expired(self, case: ZaloCase, sent: bool, reason: str) -> Outcome:
        raise AssertionError("a Zalo message has no deadline")

    def retry_event(self, failure: RetryableFailure) -> str | None:
        return "message_retry" if failure.kind is FailureKind.PER_MESSAGE else None

    def settled(self, case: ZaloCase | None, rec: Record, order: Order | None, outcome: Outcome) -> None:
        trace = trace_id(rec.event.traceparent)
        if outcome.status == SKIPPED:
            log.info("message_skipped key=%s reason=%s", rec.id, outcome.reason)
        elif outcome.status == FAILED:
            log.warning("message_failed key=%s kind=PERMANENT reason=%s trace_id=%s", rec.id, outcome.reason, trace)
        elif outcome.status == DEAD_LETTER:
            log.warning(
                "message_failed key=%s kind=PER_MESSAGE attempts=%d: giving up trace_id=%s", rec.id, rec.attempts, trace
            )
        elif outcome.status == NOT_APPLIED:
            log.warning(
                "order_not_applied key=%s op=%s date=%s reason=%s trace_id=%s",
                rec.id,
                order.op.value if order else "?",
                order.date if order else "?",
                outcome.reason,
                trace,
            )
        if case is not None and outcome.status != SKIPPED:
            m = case.message
            if not m.is_self and not m.sender_id:  # keyed by name: a weaker guard, so it is counted
                log.info("sender_id_missing channel=%s key=%s trace_id=%s", CHANNEL, rec.id, trace)
        self.status.set(PipelineState.OK)


def _publisher_reason(result: PublishFailed) -> str:
    detail = f"publisher {result.status if result.status is not None else 'network'}"
    return detail + (f": {result.reason}" if result.reason else "")

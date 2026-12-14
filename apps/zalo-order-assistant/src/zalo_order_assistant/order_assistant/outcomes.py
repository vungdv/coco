"""The outcome statuses an intent can settle an event with (order-intake 2.2, 2.design.md "Outcomes"). Every one but
`done` is in the audit view. `retry_cap` is the queue's own (`intake_queue.port.DEAD_LETTER`). Reasons are fixed codes,
never text or a name."""

from __future__ import annotations

from zalo_order_assistant.intake_queue.port import Outcome

DONE = "done"
SKIPPED = "skipped"
NOT_AN_ORDER = "not_an_order"
NOT_APPLIED = "not_applied"  # the line was not, or could not be, applied: nothing open (spec v2 Z8), or no sender id
FAILED = "failed"


def done(order_id: str | None, result: object = None) -> Outcome:
    return Outcome(DONE, "", order_id, result)


def not_an_order(reason: str) -> Outcome:
    return Outcome(NOT_AN_ORDER, reason)


def not_applied(reason: str) -> Outcome:
    return Outcome(NOT_APPLIED, reason)


def skipped(reason: str) -> Outcome:
    return Outcome(SKIPPED, reason)


def failed(reason: str, result: object = None) -> Outcome:
    return Outcome(FAILED, reason, None, result)

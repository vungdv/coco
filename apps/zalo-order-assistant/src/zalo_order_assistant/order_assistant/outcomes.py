"""The outcomes an intent can settle an event with (order-intake 2.2, 2.design.md "Outcomes"). The statuses are
`contracts.outcome_status.OutcomeStatus`; every one but `done` is in the audit view. `retry_cap` is the
Order Assistant's own, when it gives an input up. Reasons are fixed codes, never text or a name."""

from __future__ import annotations

from zalo_order_assistant.contracts.outcome import Outcome
from zalo_order_assistant.contracts.outcome_status import OutcomeStatus


def done(order_id: str | None, result: object = None) -> Outcome:
    return Outcome(OutcomeStatus.DONE, "", order_id, result)


def not_an_order(reason: str) -> Outcome:
    return Outcome(OutcomeStatus.NOT_AN_ORDER, reason)


def not_applied(reason: str) -> Outcome:
    """The line was not, or could not be, applied: nothing open (spec v2 Z8), or no sender id."""
    return Outcome(OutcomeStatus.NOT_APPLIED, reason)


def skipped(reason: str) -> Outcome:
    return Outcome(OutcomeStatus.SKIPPED, reason)


def failed(reason: str, result: object = None) -> Outcome:
    return Outcome(OutcomeStatus.FAILED, reason, None, result)

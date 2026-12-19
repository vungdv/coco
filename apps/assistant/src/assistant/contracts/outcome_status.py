"""How an input ends. The value is the text in the log and in the outcome event."""

from __future__ import annotations

from enum import StrEnum


class OutcomeStatus(StrEnum):
    """How an event was settled (order-intake 2.design.md "Outcomes"). The value is the text in
    the `event_settled` log line and in the outcome event the board reads."""

    DONE = "done"  # a line was saved
    SKIPPED = "skipped"
    NOT_AN_ORDER = "not_an_order"
    NOT_APPLIED = "not_applied"
    FAILED = "failed"
    RETRY_CAP = "retry_cap"  # given up after the last attempt: the dead letter

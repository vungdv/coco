"""How an input ends. The value is the text stored in intake.db and shown in the audit view."""

from __future__ import annotations

from enum import StrEnum


class OutcomeStatus(StrEnum):
    """How an event was settled (order-intake 2.design.md "Outcomes"). The value is the text stored in intake.db and
    shown in the audit view; every status but `done` is in the audit view."""

    DONE = "done"  # a line was saved
    SKIPPED = "skipped"
    NOT_AN_ORDER = "not_an_order"
    NOT_APPLIED = "not_applied"
    FAILED = "failed"
    RETRY_CAP = "retry_cap"  # given up after the last attempt: the dead letter

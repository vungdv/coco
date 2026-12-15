"""The `zalo` intent's guards: what is decided before the model sees the text (spec zalo-intake 3.x, ADR-0019 rule 5).

A guard's reject is the event's outcome: the model is not called. Reasons are fixed phrases, never message text.
"""

from __future__ import annotations

from datetime import date

from zalo_order_assistant.contracts.outcome import Outcome
from zalo_order_assistant.order_assistant.language.day_words import resolve
from zalo_order_assistant.order_assistant.language.injection import INJECTION, REPLY_WORDS
from zalo_order_assistant.order_assistant.outcomes import failed, not_an_order
from zalo_order_assistant.order_assistant.zalo.case import ZaloCase

EARLIEST_CREATED = date(2020, 1, 1)  # a day in Vietnam, as `ZaloCase.created` is
INVALID_CREATED = "extractor: invalid created date"  # the reason code from before ADR-0019, kept


def guard(case: ZaloCase, max_days_ahead: int) -> Outcome | None:
    """Sets the case's named day; returns the outcome when the model must not be asked."""
    if case.created < EARLIEST_CREATED:  # `sent_at` had no day in Vietnam (`NO_DAY`), or was before 2020 there
        return failed(INVALID_CREATED)
    if REPLY_WORDS.search(case.message.text):
        return not_an_order(INJECTION)
    day = resolve(case.message.text, case.created, max_days_ahead)
    if day.reason:  # past day, invalid date, several days, beyond the horizon: no need to ask the model
        return not_an_order(day.reason)
    case.day = day.date
    return None

"""The pre-order intent's guards: what is decided before the model sees the text (spec preorder 3.x, ADR-0019 rule 5).

A guard's reject means the model is not called. A message that is not a clear order (reply words, a past day, an
invalid day, several days, beyond the horizon) is an unclear note with the reason (spec preorder 2.6); a message
with no day it was written on has no line to make and fails. Reasons are fixed phrases, never message text.
"""

from __future__ import annotations

from datetime import date

from assistant.contracts.outcome import Outcome
from assistant.order_assistant.language.day_words import resolve
from assistant.order_assistant.language.injection import INJECTION, REPLY_WORDS
from assistant.order_assistant.outcomes import failed
from assistant.order_assistant.preorder.case import PreorderCase
from assistant.order_assistant.preorder.checks import Checked, unclear

EARLIEST_CREATED = date(2020, 1, 1)  # a day in Vietnam, as `PreorderCase.created` is
INVALID_CREATED = "extractor: invalid created date"  # the reason code from before ADR-0019, kept


def guard(case: PreorderCase, max_days_ahead: int) -> Checked | Outcome | None:
    """Sets the case's named day; returns the unclear note or the outcome when the model must not be asked."""
    if case.created < EARLIEST_CREATED:  # `sent_at` had no day in Vietnam (`NO_DAY`), or was before 2020 there
        return failed(INVALID_CREATED)
    day = resolve(case.message.text, case.created, max_days_ahead)
    if not day.reason:
        case.day = day.date  # also for an unclear note: it goes to the day the message names (2.6)
    if REPLY_WORDS.search(case.message.text):
        return unclear(INJECTION)
    if day.reason:  # past day, invalid date, several days, beyond the horizon: no need to ask the model
        return unclear(day.reason)
    return None

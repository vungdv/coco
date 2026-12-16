"""Understanding one input, up to the line it asks for: guard, ask once, check, resolve (ADR-0019 rules 5 and 8).

Nothing here writes. The worker calls it for every event without a stored line, and the accuracy runs call it to
measure an intent on its fixtures.
"""

from __future__ import annotations

from typing import Any

from assistant.contracts.outcome import Outcome
from assistant.events import Order
from assistant.order_assistant.intent import OrderIntent


def read_line[Case](intent: OrderIntent[Case, Any, Any], case: Case, timeout: float | None = None) -> Order | Outcome:
    """The line, or the outcome when there is none. Raises ModelUnavailable, ModelTimeout or ModelInvalid.

    `timeout` caps the model call below the intent's own timeout."""
    if (guarded := intent.guard(case)) is not None:  # a line or an outcome without asking the model
        return guarded
    checked = intent.check(case, intent.ask(case, timeout))
    if isinstance(checked, Outcome):
        return checked
    return intent.resolve(case, checked)

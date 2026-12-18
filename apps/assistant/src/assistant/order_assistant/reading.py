"""Understanding one input, up to the line it asks for: get the request, ask once, plan (ADR-0019 rules 5 and 8).

Nothing here writes. The worker calls it for every event without a stored line, and the accuracy runs call it to
measure an intent on its fixtures.
"""

from __future__ import annotations

from typing import Any

from assistant.contracts.outcome import Outcome
from assistant.events import Order
from assistant.order_assistant.intent import ModelRequest, OrderIntent


def read_line[Case](intent: OrderIntent[Case, Any], case: Case, timeout: float | None = None) -> Order | Outcome:
    """The line, or the outcome when there is none. Raises ModelUnavailable, ModelTimeout or ModelInvalid.

    `timeout` caps the model call below the intent's own timeout."""
    step = intent.get_request(case)
    if not isinstance(step, ModelRequest):  # a line or an outcome without asking the model
        return step
    answer = intent.model.ask(step.query, step.instructions, step.prompt, timeout=timeout)
    return intent.plan(case, answer)

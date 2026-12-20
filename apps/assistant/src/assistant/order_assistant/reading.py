"""Understanding one input, up to the line it asks for: get the request, ask once, plan (ADR-0019 rules 5 and 8).

Nothing here writes. The accuracy runs call it to measure an intent on its fixtures. The worker runs the same three
steps itself, so that it can check the time left before the model call.
"""

from __future__ import annotations

from assistant.contracts.model import ModelRequest
from assistant.contracts.outcome import Outcome
from assistant.events import Order
from assistant.order_assistant.intent import OrderIntent
from assistant.ports import AnswerModel


def read_line[Case](
    intent: OrderIntent[Case], case: Case, model: AnswerModel, timeout: float | None = None
) -> Order | Outcome:
    """The line, or the outcome when there is none. Raises ModelUnavailable, ModelTimeout or ModelInvalid.

    `timeout` caps the model call below the model's own timeout."""
    step = intent.get_request(case)
    if not isinstance(step, ModelRequest):  # a line or an outcome without asking the model
        return step
    return intent.plan(case, model.ask(step, timeout=timeout))

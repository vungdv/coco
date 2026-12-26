"""Whether the inputs of each kind can become orders, as the loop last found it (ADR-0031, ADR-0032; preorder 8.3,
8.4). There is one state for each kind, and each change is logged once. It asks no system anything, so it can be shown
while Supabase is down."""

from collections.abc import Iterable
from typing import Literal

from assistant.failures import Unavailable
from assistant.telemetry import health_log

State = Literal["OK", "API_KEY_REFUSED", "ORDER_SERVICE_UNAVAILABLE", "MODEL_UNAVAILABLE"]


def _state_of(error: Unavailable) -> State:
    """What is down, from the failure's fixed label, such as "model.not_found" or "order_book.http_401". A key that the
    model refuses is the model's (preorder 9.7)."""
    part, _, what = error.error_type.partition(".")
    if part == "model":
        return "MODEL_UNAVAILABLE"
    return "API_KEY_REFUSED" if what in ("http_401", "http_403") else "ORDER_SERVICE_UNAVAILABLE"


class Pipeline:
    """The loop tells it what happened. A kind's state is the queue's while no event can be taken, as that stops every
    kind; else it is what the kind's last try found."""

    def __init__(self, intents: Iterable[str]) -> None:
        self._tried: dict[str, State] = dict.fromkeys(intents, "OK")
        self._queue: State = "OK"
        self._logged = dict(self._tried)

    def state(self, intent: str) -> State:
        return self._tried[intent] if self._queue == "OK" else self._queue

    def queue_answered(self) -> None:
        self._queue = "OK"
        self._log_changes(None)

    def queue_failed(self, error: Exception) -> None:
        """No event could be taken. No event is to blame, so any error counts."""
        self._queue = _state_of(error) if isinstance(error, Unavailable) else "ORDER_SERVICE_UNAVAILABLE"
        self._log_changes(error)

    def handled(self, intent: str) -> None:
        """An event was handled. The one that failed comes back first, so this means that its cause is gone."""
        self._tried[intent] = "OK"
        self._log_changes(None)

    def failed(self, intent: str, error: Exception) -> None:
        """An event could not be handled. An error that does not say what is down may be this event's own, so it
        changes no state (preorder 9.8)."""
        if isinstance(error, Unavailable):
            self._tried[intent] = _state_of(error)
            self._log_changes(error)

    def _log_changes(self, error: Exception | None) -> None:
        for intent, before in self._logged.items():
            if (now := self.state(intent)) != before:
                self._logged[intent] = now
                health_log.pipeline_state(intent, now, before, error)

"""What the Order Assistant shows on the console and in the log about its own health (order-intake 2.design.md
"Failures and the status line", ADR-0031):

    [status] zalo=<state>      whether a Zalo message can become an order
    [status] voice=<state>     whether a spoken command can

One state per intent, shown at the start and on each change. It asks no other system anything, so it can still be shown
when Supabase is down.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from assistant.events import PipelineState

log = logging.getLogger(__name__)

_ACTION = {
    PipelineState.PUBLISHER_UNAUTHORIZED: "Supabase rejected the API key (401/403); fix SUPABASE_API_KEY",
    PipelineState.PUBLISHER_UNAVAILABLE: "Supabase is unreachable or overloaded; check the network and Supabase status",
    PipelineState.EXTRACTOR_UNAVAILABLE: "Ollama is not reachable or the model is missing; start Ollama",
}


class IntentStatus:
    """One intent's pipeline state. A state that is not OK is logged as an error, with the fix, when it changes
    (preorder 8.1, 8.3, 8.4)."""

    def __init__(self, name: str, on_status: Callable[[str], None] | None = None) -> None:
        self.name, self._on_status = name, on_status
        self.state = PipelineState.OK

    def set(self, state: str) -> None:
        state = PipelineState(state)
        if state == self.state:
            return
        previous, self.state = self.state, state
        if state is PipelineState.OK:
            log.warning("pipeline_state channel=%s state=OK (recovered from %s)", self.name, previous.value)
        else:
            log.error("pipeline_state channel=%s state=%s: %s", self.name, state.value, _ACTION[state])
        self.emit()

    def emit(self) -> None:
        if self._on_status is not None:
            self._on_status(f"{self.name}={self.state.value}")

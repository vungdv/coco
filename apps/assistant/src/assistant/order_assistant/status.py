"""What the Order Assistant shows on the console and in the log (order-intake 2.design.md "Failures and the
status line"):

    [status] pipeline=<state> queued=<n>     whether orders can be saved, and the Zalo messages waiting
    [status] voice=<state>                   the voice side, on each change
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from assistant.events import PipelineState

log = logging.getLogger(__name__)

_ACTION = {
    PipelineState.OK: "",
    PipelineState.PUBLISHER_UNAUTHORIZED: "Supabase rejected the API key (401/403); fix SUPABASE_API_KEY",
    PipelineState.PUBLISHER_UNAVAILABLE: "Supabase is unreachable or overloaded; check the network and Supabase status",
    PipelineState.EXTRACTOR_UNAVAILABLE: "Ollama is not reachable or the model is missing; start Ollama",
}


class PipelineStatus:
    """The pipeline state and the Zalo messages waiting. A state that is not OK is logged as an error when it changes
    (preorder 8.1, 8.3, 8.4)."""

    def __init__(
        self,
        queued: Callable[[], int],
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self._queued, self._on_status = queued, on_status
        self.state = PipelineState.OK

    @property
    def queued(self) -> int:
        return self._queued()

    def set(self, state: str) -> None:
        state = PipelineState(state)
        if state == self.state:
            return
        previous, self.state = self.state, state
        if state is PipelineState.OK:
            log.warning("pipeline_state state=OK (recovered from %s)", previous.value)
        else:
            log.error("pipeline_state state=%s: %s", state.value, _ACTION[state])
        self.emit()

    def emit(self) -> None:
        if self._on_status is not None:
            self._on_status(f"pipeline={self.state.value} queued={self.queued}")


class LaneStatus:
    """One lane's state as `<name>=<state>`, shown when it changes."""

    def __init__(self, name: str, on_status: Callable[[str], None] | None = None) -> None:
        self.name, self._on_status = name, on_status
        self.state = ""

    def set(self, state: str) -> None:
        if state != self.state:
            self.state = str(state)
            if self._on_status:
                self._on_status(f"{self.name}={state}")

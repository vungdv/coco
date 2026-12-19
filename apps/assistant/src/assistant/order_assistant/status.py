"""Whether each intent's inputs can become orders, as the last try found it (order-intake 2.design.md "Failures and
the pipeline state", ADR-0031, ADR-0032). One state per intent, logged on each change. It asks no other system
anything, so it can still be logged when Supabase is down.
"""

from __future__ import annotations

import logging

from assistant.events import PipelineState

log = logging.getLogger(__name__)

_ACTION = {
    PipelineState.PUBLISHER_UNAUTHORIZED: "Supabase rejected the API key (401/403); fix SUPABASE_API_KEY",
    PipelineState.PUBLISHER_UNAVAILABLE: "Supabase is unreachable or overloaded; check the network and Supabase status",
    PipelineState.EXTRACTOR_UNAVAILABLE: "Ollama is not reachable or the model is missing; start Ollama",
}


class IntentStatus:
    """One intent's pipeline state. A state that is not OK is logged as an error, with the fix, when it changes
    (preorder 8.3, 8.4)."""

    def __init__(self, name: str) -> None:
        self.name = name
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

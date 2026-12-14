"""What the Order Assistant shows on the console and repeats in the log (order-intake 2.design.md "Failures and the
status line"). The status line keeps the form it had before ADR-0019:

    [status] reader=<state> pipeline=<state> queued=<n>     the Zalo side
    [status] voice=<state>                                  the voice side, on each change
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from zalo_order_assistant.events import PipelineState, ReaderState, ReaderStatus

log = logging.getLogger(__name__)

_ACTION = {
    PipelineState.OK: "",
    PipelineState.PUBLISHER_UNAUTHORIZED: "Supabase rejected the API key (401/403); fix SUPABASE_API_KEY",
    PipelineState.PUBLISHER_UNAVAILABLE: "Supabase is unreachable or overloaded; check the network and Supabase status",
    PipelineState.EXTRACTOR_UNAVAILABLE: "Ollama is not reachable or the model is missing; start Ollama",
}


class PipelineStatus:
    """The reader state, the pipeline state and the Zalo messages waiting. A state that is not OK is logged as an error
    when it changes, and again every `repeat_seconds` while it lasts (zalo-intake 8.1-8.4). Safe from any thread."""

    def __init__(
        self,
        queued: Callable[[], int],
        on_status: Callable[[str], None] | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        repeat_seconds: float = 60.0,
    ) -> None:
        self._queued, self._on_status, self._clock = queued, on_status, clock
        self.repeat_seconds = repeat_seconds
        self.state = PipelineState.OK
        self.reader_state: ReaderStatus | None = None
        self._logged_at = 0.0
        self._lock = threading.RLock()

    @property
    def queued(self) -> int:
        return self._queued()

    def reader(self, event: ReaderState) -> None:
        with self._lock:
            if event.state != self.reader_state:
                self.reader_state = event.state
                level = logging.INFO if event.state is ReaderStatus.READY else logging.WARNING
                log.log(level, "reader_state state=%s", event.state.value)
                self.emit()

    def set(self, state: str) -> None:
        with self._lock:
            state = PipelineState(state)
            if state == self.state:
                return
            previous, self.state = self.state, state
            self._logged_at = self._clock()
            if state is PipelineState.OK:
                log.warning("pipeline_state state=OK (recovered from %s)", previous.value)
            else:
                log.error("pipeline_state state=%s: %s", state.value, _ACTION[state])
            self.emit()

    def tick(self) -> None:
        with self._lock:
            if self.state is PipelineState.OK:
                return
            now = self._clock()
            if now - self._logged_at >= self.repeat_seconds:
                self._logged_at = now
                log.error(
                    "pipeline_state state=%s still (retrying without limit): %s", self.state.value, _ACTION[self.state]
                )

    def emit(self) -> None:
        if self._on_status is not None:
            reader = self.reader_state.value if self.reader_state else "STARTING"
            self._on_status(f"reader={reader} pipeline={self.state.value} queued={self.queued}")


class LaneStatus:
    """One lane's state as `<name>=<state>`, shown when it changes."""

    def __init__(self, name: str, on_status: Callable[[str], None] | None = None) -> None:
        self.name, self._on_status = name, on_status
        self.state = ""
        self._lock = threading.Lock()

    def set(self, state: str) -> None:
        with self._lock:
            if state != self.state:
                self.state = str(state)
                if self._on_status:
                    self._on_status(f"{self.name}={state}")

    def tick(self) -> None:
        pass

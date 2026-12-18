"""The Zalo reader's state event, `intake.zalo.reader-state.v1`: a `ReaderState` as a CloudEvent and back.

The contract between the Zalo reader app, which publishes it to `reader.state`, and the runner, which consumes it
(ADR-0027). Its JSON Schema is `apps/zalo-reader/contracts/intake.zalo.reader-state.v1.schema.json`. Data only, no I/O.
Attributes:

- `id`: a new one for every state, so two equal states are two events
- `source`: `/channels/zalo/reader`
- `time`: when the reader published it; the runner shows it only while recent
- `data`: `{"state", "fatal"}`
"""

from __future__ import annotations

from assistant.events import ReaderState, ReaderStatus
from assistant.intake_queue import CloudEvent

READER_STATE_V1 = "intake.zalo.reader-state.v1"
SOURCE = "/channels/zalo/reader"


def to_state(e: CloudEvent) -> ReaderState:
    """Raises ValueError when the event is not a well-formed reader state."""
    d = e.data
    if e.type != READER_STATE_V1 or e.time is None or not isinstance(d, dict) or not isinstance(d.get("fatal"), bool):
        raise ValueError("not an intake.zalo.reader-state.v1 event")
    state = ReaderStatus(str(d.get("state")))  # ValueError for an unknown state
    if state is ReaderStatus.NOT_RUNNING:  # the Assistant's own word, never published
        raise ValueError("not an intake.zalo.reader-state.v1 event")
    return ReaderState(state, fatal=d["fatal"])

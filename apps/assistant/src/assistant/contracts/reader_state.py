"""The Zalo reader's state event, `intake.zalo.reader-state.v1`: a `ReaderState` as a CloudEvent and back.

The contract between the Zalo channel, which publishes it to `reader.state`, and the runner, which consumes it. Data
only, no I/O. Attributes:

- `id`: a new one for every state, so two equal states are two events
- `source`: `/channels/zalo/reader`
- `traceparent`: a new trace, started when the state changed
- `data`: `{"state", "fatal"}`
"""

from __future__ import annotations

import uuid
from datetime import datetime

from assistant.events import VN_TZ, ReaderState, ReaderStatus
from assistant.intake_queue import CloudEvent

READER_STATE_V1 = "intake.zalo.reader-state.v1"
SOURCE = "/channels/zalo/reader"


def to_event(s: ReaderState, traceparent: str) -> CloudEvent:
    return CloudEvent(
        id=uuid.uuid4().hex,
        source=SOURCE,
        type=READER_STATE_V1,
        time=datetime.now(VN_TZ),
        traceparent=traceparent,
        data={"state": s.state.value, "fatal": s.fatal},
    )


def to_state(e: CloudEvent) -> ReaderState:
    """Raises ValueError when the event is not a well-formed reader state."""
    d = e.data
    if e.type != READER_STATE_V1 or not isinstance(d, dict) or not isinstance(d.get("fatal"), bool):
        raise ValueError("not an intake.zalo.reader-state.v1 event")
    return ReaderState(ReaderStatus(str(d.get("state"))), fatal=d["fatal"])  # ValueError for an unknown state

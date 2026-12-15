"""The intake queue (ADR-0019): channels put CloudEvents in, one consumer takes them one at a time and settles each,
and the queue hands the outcome back to the channel that put the event. Spec: docs/specs/order-intake/.

Import from this package only; its modules are private. The in-memory fake for tests is `intake_queue.testing`."""

from zalo_order_assistant.intake_queue._envelope import IntakeEvent, channel_of
from zalo_order_assistant.intake_queue._port import (
    DEAD_LETTER,
    INTERRUPTED,
    ChannelStats,
    Closed,
    IntakeQueue,
    Outcome,
    OutcomeStatus,
    Record,
    Recovery,
    State,
    StateError,
)
from zalo_order_assistant.intake_queue._sqlite import SCHEMA_VERSION, SchemaVersionError, SqliteIntakeQueue

__all__ = [
    "DEAD_LETTER",
    "INTERRUPTED",
    "SCHEMA_VERSION",
    "ChannelStats",
    "Closed",
    "IntakeEvent",
    "IntakeQueue",
    "Outcome",
    "OutcomeStatus",
    "Record",
    "Recovery",
    "SchemaVersionError",
    "SqliteIntakeQueue",
    "State",
    "StateError",
    "channel_of",
]

"""The outcome event, `assistant.order.outcome.v1`: how the Order Assistant ended one input (ADR-0021).

The Order Assistant publishes it to the input's `replyto`, just before it acks the input. An input that named none has
no outcome event: only the log has its outcome (ADR-0030). Attributes:

- `id`: the input's `source` and `id` joined, so a reader can tell a repeated outcome
- `source`: `/assistant`
- `subject`: the input's `id`
- `traceparent`: the input's
- `data`: `{"channel", "sent_at", "status", "reason", "order_id", "result"}`. `sent_at` is when the input was made.
  `result` is the channel's answer (voice: what the board shows); it may hold a customer's name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from assistant.contracts.outcome_status import OutcomeStatus
from assistant.intake_queue import CloudEvent

OUTCOME_V1 = "assistant.order.outcome.v1"
SOURCE = "/assistant"


@dataclass(frozen=True)
class Outcome:
    status: OutcomeStatus
    reason: str = ""  # a fixed reason code, never text or a name
    order_id: str | None = None
    result: Any = field(default=None, repr=False)  # the channel's answer, as JSON; may hold names, so never logged


def to_event(source: CloudEvent, channel: str, outcome: Outcome) -> CloudEvent:
    """The outcome of `source`, an input handled for `channel`."""
    return CloudEvent(
        id=f"{source.source}|{source.id}",
        source=SOURCE,
        type=OUTCOME_V1,
        subject=source.id,
        traceparent=source.traceparent,
        data={
            "channel": channel,
            "sent_at": source.time.isoformat() if source.time else None,
            "status": outcome.status.value,
            "reason": outcome.reason,
            "order_id": outcome.order_id,
            "result": outcome.result,
        },
    )

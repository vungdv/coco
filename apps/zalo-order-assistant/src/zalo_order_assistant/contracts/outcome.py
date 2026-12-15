"""The outcome event, `assistant.order.outcome.v1`: how the Order Assistant ended one input (ADR-0021).

The Order Assistant publishes it, in the same transaction as the ack of the input, to the `journal` queue and, when the
input named a `replyto`, to that queue too. Attributes:

- `id`: the input's `source` and `id` joined, so a repeated outcome is stored once
- `source`: `/assistant`
- `subject`: the input's `id`
- `traceparent`: the input's
- `data`: `{"channel", "sent_at", "status", "reason", "order_id", "result"}`. `channel` and `sent_at` (when the input
  was made) are for the journal. `result` is the channel's answer (voice: the board's `PATCH` result); it may hold a
  customer's name, so the journal never stores it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.intake_queue import CloudEvent

OUTCOME_V1 = "assistant.order.outcome.v1"
SOURCE = "/assistant"


@dataclass(frozen=True)
class Outcome:
    status: OutcomeStatus
    reason: str = ""  # a fixed reason code, never text or a name
    order_id: str | None = None
    result: Any = field(default=None, repr=False)  # the channel's answer, as JSON; may hold names, so never logged


@dataclass(frozen=True)
class Reported:
    """An outcome event read back."""

    channel: str
    key: str  # the input's id
    sent_at: datetime | None
    outcome: Outcome
    traceparent: str | None = None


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


def from_event(e: CloudEvent) -> Reported:
    """Raises ValueError when the event is not a well-formed outcome."""
    d = e.data
    if e.type != OUTCOME_V1 or not isinstance(d, dict) or e.subject is None:
        raise ValueError(f"not an {OUTCOME_V1} event")
    try:
        sent_at = datetime.fromisoformat(d["sent_at"]) if d.get("sent_at") else None
        outcome = Outcome(OutcomeStatus(d["status"]), str(d.get("reason") or ""), d.get("order_id"), d.get("result"))
        return Reported(str(d["channel"]), e.subject, sent_at, outcome, e.traceparent)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"not an {OUTCOME_V1} event") from exc

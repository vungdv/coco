"""The voice command: one claimed `Command`, and its event shape, `intake.voice.command.v1`, as a CloudEvent and back.

The contract between the voice channel and the `voice` intent: both import this module, and neither imports the other.
Data only, no I/O. The voice channel wraps with `to_event`; the consumer (the Order Assistant's
voice intent) unwraps with `to_command`. Attributes (order-intake 2.design.md "Envelope"):

- `id`: the command's id; with the channel, the duplicate key, and the Order API's `external_id`. Made by the
  database for a command sent from the board (`send_voice_command`), or the `voice_commands` row id for one the voice
  channel claimed
- `source`: `/channels/voice`. The Voice Command API key acts for one restaurant and the claim does not name it, so
  the channel adds no segment
- `time`: when the chef spoke the command (`created_at`)
- `subject`: none; the customer is the spoken name, matched by code against the claim's orders
- `traceparent`: the trace of the claim; the Order API call and the ack carry it
- `replyto`: where the Order Assistant publishes the outcome for the board: `replies.voice.<user id>`, the chef's
  own reply queue, for a command sent from the board; `replies.voice` for one the voice channel claimed
- `data`: `{"transcript", "delivery_date", "orders", "deadline"}`; `deadline` is the Unix time by which the command
  must be settled, set by the channel from the claim's lease (order-intake 3.2)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from assistant.contracts.queues import REPLIES_VOICE
from assistant.intake_queue import CloudEvent

CHANNEL = "voice"
# The `result.error` of a command whose line was sent with no final answer: the line may be stored (order-intake 3.8).
RESULT_UNKNOWN = "result_unknown"
COMMAND_V1 = "intake.voice.command.v1"
SOURCE = f"/channels/{CHANNEL}"

# The answer for a command the Assistant gave up on, from whether a line was sent and the reason: the `result` of the
# board's `failed`. The `voice` intent builds it.
GivenUp = Callable[[bool, str], dict[str, Any]]


@dataclass(frozen=True)
class DayOrder:
    """One order of the command's date, as the claim lists it: the context for name matching only."""

    customer_id: str
    customer_name: str = field(repr=False)
    quantity: int = 0
    delivered: bool = False


@dataclass(frozen=True)
class Command:
    id: str
    transcript: str = field(repr=False)  # never logged (V11)
    delivery_date: str  # YYYY-MM-DD, the date on the chef's screen
    created_at: datetime
    orders: tuple[DayOrder, ...] = ()


def to_event(c: Command, traceparent: str, deadline: float) -> CloudEvent:
    orders: list[dict[str, Any]] = [
        {
            "customer_id": o.customer_id,
            "customer_name": o.customer_name,
            "quantity": o.quantity,
            "delivered": o.delivered,
        }
        for o in c.orders
    ]
    return CloudEvent(
        id=c.id,
        source=SOURCE,
        type=COMMAND_V1,
        time=c.created_at,
        traceparent=traceparent,
        replyto=REPLIES_VOICE,
        data={"transcript": c.transcript, "delivery_date": c.delivery_date, "orders": orders, "deadline": deadline},
    )


def to_command(e: CloudEvent) -> tuple[Command, float]:
    """The command and its deadline. Raises ValueError when the event is not a well-formed voice command."""
    d = e.data
    if e.type != COMMAND_V1 or e.time is None or not isinstance(d, dict):
        raise ValueError("not an intake.voice.command.v1 event")
    try:
        orders = tuple(
            DayOrder(str(o["customer_id"]), str(o["customer_name"]), int(o["quantity"]), bool(o["delivered"]))
            for o in d["orders"]
        )
        command = Command(e.id, str(d["transcript"]), str(d["delivery_date"]), e.time, orders)
        return command, float(d["deadline"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("not an intake.voice.command.v1 event") from exc

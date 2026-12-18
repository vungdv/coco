"""The voice command: the `Command` the chef spoke, and its event shape, `intake.voice.command.v1`.

The contract between the board's `send_voice_command` (supabase/migrations/20261218010000_voice_command_queue.sql)
and the `voice` intent. Data only, no I/O. The database makes the event; the consumer (the Order Assistant's voice
intent) unwraps it with `to_command`. Attributes (order-intake 2.design.md "Envelope"):

- `id`: the command's id; with the channel, the duplicate key, and the Order API's `external_id`
- `source`: `/channels/voice`
- `time`: when the chef spoke the command
- `subject`: none; the customer is the spoken name, matched by code against the day's orders
- `traceparent`: the trace of the command; the Order API call carries it
- `replyto`: where the Order Assistant publishes the outcome for the board: `replies.voice.<user id>`, the chef's own
  reply queue
- `data`: `{"transcript", "delivery_date", "orders", "deadline"}`; `orders` are the day's orders at the time of
  sending; `deadline` is the Unix time by which the command must be settled (order-intake 3.2)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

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

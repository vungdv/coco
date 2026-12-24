"""A spoken command as its event carries it: what is needed to carry it out, beside the decision. The database makes the
event (`send_voice_command` in supabase/migrations/20261218010000_voice_command_queue.sql)."""

import datetime as dt
from dataclasses import dataclass, field

from assistant.event import CloudEvent
from assistant.voice.guard import spoken
from assistant.voice.names import Customer


@dataclass(frozen=True)
class Command:
    id: str
    transcript: str = field(repr=False)
    spoken_at: dt.datetime
    delivery_date: dt.date  # the day on the chef's screen
    deadline: float  # the Unix time by which the chef must have an answer (order-intake 3.2)
    customers: tuple[Customer, ...]  # those with an order that day, for matching the name only


def read_command(event: CloudEvent) -> Command:
    """Raises ValueError, which never quotes the event, when it is not a well-formed command."""
    try:
        _, _, on_screen = spoken(event)
        assert event.time is not None  # spoken has checked it
        customers = tuple(Customer(str(o["customer_id"]), str(o["customer_name"])) for o in event.data["orders"])
        deadline = float(event.data["deadline"])
        return Command(event.id, event.data["transcript"], event.time, on_screen, deadline, customers)
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"not a well-formed {event.type} event") from None

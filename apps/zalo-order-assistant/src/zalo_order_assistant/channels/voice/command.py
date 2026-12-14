"""One claimed voice command, as the Voice Command API gives it (spec v3 §5). No logic, no I/O."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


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

"""Which orders staff changed after the assistant wrote them (docs/architecture/agent-evals.md, "Layer 3: learn").

Pure: it takes the orders as the order ledger's read model gives them, and says what to show the reviewer. A correction
is a hint, not a verdict: customers also change orders in person, so a person decides who was wrong."""

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from assistant.preorder.lines import SOURCE as ZALO
from assistant.vietnamese import VN_TZ
from assistant.voice.lines import SOURCE as VOICE

STAFF = "staff"  # a change made on the board (row-commands, walk-in)
ASSISTANT = frozenset({ZALO, VOICE})
# The chef's voice corrects a Zalo order, and also a command that was heard wrongly before it.
CORRECTING = frozenset({STAFF, VOICE})


@dataclass(frozen=True)
class Line:
    source: str
    op: str
    change: int  # what it added to the total, or took off it
    asked: int | None  # the quantity asked for
    message: str = field(repr=False)
    stored: dt.datetime

    @property
    def corrects(self) -> bool:
        """It changes the order. A note does not, nor does a total that was right already; a delete always does."""
        return self.source in CORRECTING and (self.op == "delete" or (self.op != "note" and self.change != 0))


@dataclass(frozen=True)
class Order:
    customer: str = field(repr=False)
    day: dt.date
    lines: tuple[Line, ...]


@dataclass(frozen=True)
class Corrected:
    """An order to review: its lines in the order they were stored, and which of them are corrections."""

    order: Order
    lines: tuple[Line, ...]
    corrections: frozenset[int]


def corrected(orders: Iterable[Order], since: dt.datetime) -> list[Corrected]:
    """The orders with a correction stored at `since` or later, the latest correction last."""
    found = []
    for order in orders:
        # By when they were stored, not when they were written: a message handled late came after the change before it.
        lines = tuple(sorted(order.lines, key=lambda line: line.stored))
        first = next((i for i, line in enumerate(lines) if line.source in ASSISTANT), len(lines))
        corrections = frozenset(i for i, line in enumerate(lines) if i > first and line.corrects)
        if any(lines[i].stored >= since for i in corrections):
            found.append(Corrected(order, lines, corrections))
    return sorted(found, key=lambda c: max(c.lines[i].stored for i in c.corrections))


def render(found: Sequence[Corrected]) -> str:
    """The review list. It holds customers' words, so it is for the reviewer's screen only."""
    return "\n\n".join(_one(n, c) for n, c in enumerate(found, start=1))


def _one(n: int, c: Corrected) -> str:
    rows = [f"{n}. {printable(c.order.customer)}, order for {c.order.day.isoformat()}"]
    total = 0
    for i, line in enumerate(c.lines):
        total += line.change
        mark = "->" if i in c.corrections else "  "
        asked = "" if line.asked is None else f" {line.asked}"
        words = f'  "{printable(line.message)}"' if line.message.strip() else ""
        when = line.stored.astimezone(VN_TZ).strftime("%Y-%m-%d %H:%M")
        rows.append(f"   {mark} {when}  {line.source:<6} {line.op}{asked}, total {total}{words}")
    return "\n".join(rows)


def printable(text: str) -> str:
    """On one line, without control characters: a customer's message must not be able to command the terminal."""
    return "".join(c for c in " ".join(text.split()) if c.isprintable())

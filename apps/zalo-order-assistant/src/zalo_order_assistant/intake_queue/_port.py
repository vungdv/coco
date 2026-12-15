"""The intake queue port: what channels and the consumer may ask of the queue (ADR-0019, order-intake 2.design.md).

Channels and the consumer import only this module and `envelope`; `main.py` picks the adapter (SQLite in production,
the in-memory fake in tests). Both adapters pass the same contract suite (tests/intake_queue/).

States: queued -> processing (take) -> queued (release) | settled (settle, or release after the last attempt)
-> closed (close). The queue never reads `data` or the stored line.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from zalo_order_assistant.intake_queue._envelope import IntakeEvent

# The channel taken first: the chef is waiting at the board and the command's lease is running (ADR-0019 rule 4).
PRIORITY_CHANNELS: tuple[str, ...] = ("voice",)
INTERRUPTED = "interrupted"  # the reason when the last attempt was cut off by an unclean exit


class State(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    SETTLED = "settled"
    CLOSED = "closed"


class OutcomeStatus(StrEnum):
    """How an event was settled (order-intake 2.design.md "Outcomes"). The value is the text stored in intake.db and
    shown in the audit view; every status but `done` is in the audit view."""

    DONE = "done"  # a line was saved
    SKIPPED = "skipped"
    NOT_AN_ORDER = "not_an_order"
    NOT_APPLIED = "not_applied"
    FAILED = "failed"
    RETRY_CAP = "retry_cap"  # given up after the last attempt: the dead letter


DEAD_LETTER = OutcomeStatus.RETRY_CAP  # the status of an event given up after its last attempt (order-intake 2.2)


class StateError(RuntimeError):
    """An operation was asked of an event that is not in the state it needs (a bug in the caller)."""


@dataclass(frozen=True)
class Outcome:
    status: OutcomeStatus
    reason: str = ""  # a fixed reason code, never text or a name
    order_id: str | None = None
    # The answer for the channel's source, as JSON (voice: the PATCH `result`). It may hold names, so it is never
    # logged, and `close` erases it with `data`.
    result: Any = field(default=None, repr=False)


@dataclass(frozen=True)
class Record:
    """What the queue holds about one event. After `close`, `event.data` and `line` are None."""

    event: IntakeEvent
    state: State
    attempts: int = 0
    line: Any = None  # the line stored by `mark_sent`, re-sent by a later attempt
    sent: bool = False
    outcome: Outcome | None = None

    @property
    def channel(self) -> str:
        return self.event.channel

    @property
    def id(self) -> str:
        return self.event.id


@dataclass(frozen=True)
class Closed:
    """An event handled before the queue existed, imported as already closed (`import_closed`)."""

    event: IntakeEvent
    outcome: Outcome
    settled_at: datetime | None = None


@dataclass(frozen=True)
class Recovery:
    requeued: int = 0  # cut off by an unclean exit, one attempt counted, back in the queue
    dead_lettered: int = 0  # cut off on its last attempt: settled `retry_cap` with `interrupted`
    redelivered: int = 0  # settled but not closed: handed to its channel again


@dataclass(frozen=True)
class ChannelStats:
    queued: int = 0
    processing: int = 0
    oldest_open_age_seconds: float | None = None  # the oldest event not yet settled
    settled_unclosed: int = 0
    oldest_unclosed_age_seconds: float | None = None  # the oldest settled event its channel has not closed
    dead_lettered: int = 0  # settled or closed with `retry_cap`
    closed: int = 0

    @property
    def open(self) -> int:
        return self.queued + self.processing


OutcomeHandler = Callable[[Record], None]


class IntakeQueue(Protocol):
    max_attempts: int

    def put(self, event: IntakeEvent) -> tuple[Record, bool]:
        """Store the event as `queued`. Idempotent on (channel, id): a duplicate stores nothing and returns the
        stored record with False."""
        ...

    def get(self, channel: str, id: str) -> Record | None: ...

    def take(self, *, skip: Collection[str] = ()) -> Record | None:
        """Mark the next event `processing` and return it, or None when nothing is due.

        The oldest open event of each channel is that channel's head; later events of a channel wait behind it,
        through its retries too. A voice head goes first, and while it is not due nothing is taken. Otherwise the
        due head that was put first is taken.

        `skip` names channels that have no consumer in this process (voice turned off): their events are neither
        taken nor in the way of the others, and they stay as they are for a later start that has the consumer."""
        ...

    def mark_sent(self, channel: str, id: str, line: Any) -> None:
        """Store the line about to be sent, and the `sent` mark, before each send. Only while `processing`."""
        ...

    def release(self, channel: str, id: str, *, delay: float, count_attempt: bool, reason: str = "") -> Record:
        """Put a `processing` event back, due after `delay` seconds, at the head of its channel. With
        `count_attempt`, one attempt is counted; when that was the last one the event is settled `retry_cap`
        with `reason` instead, and handed to its channel."""
        ...

    def settle(self, channel: str, id: str, outcome: Outcome) -> None:
        """Store the outcome of a `processing` event, then hand the record to its channel's outcome handler."""
        ...

    def close(self, channel: str, id: str) -> None:
        """The channel answered its source: erase `data`, the line and the outcome's `result`; keep the envelope and
        the rest of the outcome. Idempotent on a closed event."""
        ...

    def subscribe(self, channel: str, handler: OutcomeHandler) -> None: ...

    def recover(self) -> Recovery:
        """Call once when the process starts, after the channels subscribed and before anything is taken.
        An event still `processing` was cut off by an unclean exit: one attempt is counted. Every settled event
        that is not closed is handed to its channel again."""
        ...

    def import_closed(self, items: Iterable[Closed]) -> int:
        """Store events handled before the queue existed as closed, in one transaction. Returns how many were new."""
        ...

    def stats(self) -> dict[str, ChannelStats]: ...

    def shutdown(self) -> None:
        """Release the store (the SQLite connection). Nothing else may be called after it."""
        ...


@dataclass(frozen=True)
class Head:
    """The oldest open event of one channel, as `choose_head` needs it."""

    channel: str
    seq: int
    state: State
    not_before: float


def choose_head(heads: Sequence[Head], now: float, skip: Collection[str] = ()) -> Head | None:
    """The take rule shared by every adapter (see `IntakeQueue.take`)."""
    heads = [h for h in heads if h.channel not in skip]

    def due(h: Head) -> bool:
        return h.state is State.QUEUED and h.not_before <= now

    for name in PRIORITY_CHANNELS:
        first = next((h for h in heads if h.channel == name), None)
        if first is not None:
            return first if due(first) else None
    rest = sorted((h for h in heads if h.channel not in PRIORITY_CHANNELS), key=lambda h: h.seq)
    return next((h for h in rest if due(h)), None)

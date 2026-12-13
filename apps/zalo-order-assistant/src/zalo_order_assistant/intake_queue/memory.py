"""The in-memory fake of the intake queue: the same contract as the SQLite queue, for tests (tests/intake_queue/).

A "restart" of this fake is `recover()` on the same instance: what was in memory plays the part of the file.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, replace
from typing import Any

from zalo_order_assistant.intake_queue.envelope import IntakeEvent
from zalo_order_assistant.intake_queue.port import (
    DEAD_LETTER,
    INTERRUPTED,
    ChannelStats,
    Closed,
    Head,
    Outcome,
    OutcomeHandler,
    Record,
    Recovery,
    State,
    StateError,
    choose_head,
)


@dataclass
class _Row:
    seq: int
    event: IntakeEvent
    state: State
    put_at: float
    attempts: int = 0
    not_before: float = 0.0
    line: Any = None
    sent: bool = False
    outcome: Outcome | None = None
    settled_at: float | None = None

    def record(self) -> Record:
        outcome = copy.deepcopy(self.outcome)  # its `result` is stored, not shared with the caller
        return Record(self.event, self.state, self.attempts, copy.deepcopy(self.line), self.sent, outcome)


class InMemoryIntakeQueue:
    def __init__(self, *, max_attempts: int = 5, clock: Callable[[], float] = time.time) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.max_attempts = max_attempts
        self._clock = clock
        self._rows: dict[tuple[str, str], _Row] = {}
        self._seq = 0
        self._lock = threading.Lock()
        self._handlers: dict[str, list[OutcomeHandler]] = {}

    def _require(self, channel: str, id: str, *states: State) -> _Row:
        row = self._rows.get((channel, id))
        if row is None:
            raise StateError(f"no event {channel}/{id}")
        if row.state not in states:
            raise StateError(f"event {channel}/{id} is {row.state}, not {'/'.join(states)}")
        return row

    def _handoff(self, records: Iterable[Record]) -> None:
        for rec in records:
            for handler in self._handlers.get(rec.channel, []):
                handler(rec)

    def _settle(self, row: _Row, outcome: Outcome) -> Record:
        row.state, row.outcome, row.settled_at = State.SETTLED, copy.deepcopy(outcome), self._clock()
        return row.record()

    def put(self, event: IntakeEvent) -> tuple[Record, bool]:
        with self._lock:
            key = (event.channel, event.id)
            if key in self._rows:
                return self._rows[key].record(), False
            self._seq += 1
            event = replace(event, data=copy.deepcopy(event.data))  # stored, not shared with the caller
            row = self._rows[key] = _Row(self._seq, event, State.QUEUED, self._clock())
            return row.record(), True

    def get(self, channel: str, id: str) -> Record | None:
        with self._lock:
            row = self._rows.get((channel, id))
            return row.record() if row else None

    def take(self, channel: str | None = None, *, skip: Collection[str] = ()) -> Record | None:
        with self._lock:
            heads: dict[str, _Row] = {}
            for row in sorted(self._rows.values(), key=lambda r: r.seq):
                if row.state in (State.QUEUED, State.PROCESSING):
                    heads.setdefault(row.event.channel, row)
            by_seq = {r.seq: r for r in heads.values()}
            head = choose_head(
                [Head(r.event.channel, r.seq, r.state, r.not_before) for r in heads.values()], self._clock(), skip
            )
            if head is None or (channel is not None and head.channel != channel):
                return None
            row = by_seq[head.seq]
            row.state = State.PROCESSING
            return row.record()

    def mark_sent(self, channel: str, id: str, line: Any) -> None:
        with self._lock:
            row = self._require(channel, id, State.PROCESSING)
            row.line, row.sent = copy.deepcopy(line), True

    def release(self, channel: str, id: str, *, delay: float, count_attempt: bool, reason: str = "") -> Record:
        with self._lock:
            row = self._require(channel, id, State.PROCESSING)
            if count_attempt:
                row.attempts += 1
            if count_attempt and row.attempts >= self.max_attempts:
                rec = self._settle(row, Outcome(DEAD_LETTER, reason))
            else:
                row.state, row.not_before = State.QUEUED, self._clock() + max(delay, 0.0)
                return row.record()
        self._handoff([rec])
        return rec

    def settle(self, channel: str, id: str, outcome: Outcome) -> None:
        with self._lock:
            rec = self._settle(self._require(channel, id, State.PROCESSING), outcome)
        self._handoff([rec])

    def close(self, channel: str, id: str) -> None:
        with self._lock:
            row = self._require(channel, id, State.SETTLED, State.CLOSED)
            row.state, row.line, row.event = State.CLOSED, None, replace(row.event, data=None)
            if row.outcome is not None:
                row.outcome = replace(row.outcome, result=None)

    def subscribe(self, channel: str, handler: OutcomeHandler) -> None:
        self._handlers.setdefault(channel, []).append(handler)

    def recover(self) -> Recovery:
        with self._lock:
            requeued = dead = 0
            for row in self._rows.values():
                if row.state is State.PROCESSING:
                    row.attempts += 1
                    if row.attempts >= self.max_attempts:
                        self._settle(row, Outcome(DEAD_LETTER, INTERRUPTED))
                        dead += 1
                    else:
                        row.state, row.not_before = State.QUEUED, 0.0
                        requeued += 1
            unclosed = [
                r.record() for r in sorted(self._rows.values(), key=lambda r: r.seq) if r.state is State.SETTLED
            ]
        self._handoff(unclosed)
        return Recovery(requeued, dead, len(unclosed))

    def import_closed(self, items: Iterable[Closed]) -> int:
        with self._lock:
            n = 0
            for c in items:
                key = (c.event.channel, c.event.id)
                if key in self._rows:
                    continue
                self._seq += 1
                self._rows[key] = _Row(
                    self._seq,
                    replace(c.event, data=None),
                    State.CLOSED,
                    self._clock(),
                    outcome=c.outcome,
                    settled_at=c.settled_at.timestamp() if c.settled_at else None,
                )
                n += 1
            return n

    def stats(self) -> dict[str, ChannelStats]:
        now = self._clock()
        with self._lock:
            rows = list(self._rows.values())
        out: dict[str, ChannelStats] = {}
        for ch in sorted({r.event.channel for r in rows}):
            mine = [r for r in rows if r.event.channel == ch]
            open_ = [r.put_at for r in mine if r.state in (State.QUEUED, State.PROCESSING)]
            unclosed = [r.settled_at or now for r in mine if r.state is State.SETTLED]
            out[ch] = ChannelStats(
                queued=sum(r.state is State.QUEUED for r in mine),
                processing=sum(r.state is State.PROCESSING for r in mine),
                oldest_open_age_seconds=now - min(open_) if open_ else None,
                settled_unclosed=len(unclosed),
                oldest_unclosed_age_seconds=now - min(unclosed) if unclosed else None,
                dead_lettered=sum(r.outcome is not None and r.outcome.status == DEAD_LETTER for r in mine),
                closed=sum(r.state is State.CLOSED for r in mine),
            )
        return out

    def shutdown(self) -> None:
        pass

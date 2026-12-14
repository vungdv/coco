"""The voice channel: claims the chef's commands from the Voice Command API into the intake queue, and acks each
settled command with `PATCH`, then closes it (ADR-0019 step 2; order-intake 2.design.md "Voice channel").

ADR-0019 rule 1: it only carries. It never reads the transcript; it maps an outcome to the API's answer.

- Back-pressure (3.5): it claims nothing while a voice event is not closed, so one command at a time is held, and an
  ack that keeps failing holds only this channel (3.7). The Zalo consumer goes on.
- The deadline (3.2): each event carries the time by which it must be settled, the claim's lease less a reserve for
  the ack, so the board gets its answer before the lease gives the command out again.
- Duplicates (3.9): a command already in the queue is not put again. If it is settled and not closed, it is acked
  again; if it is closed, its result is gone, so it is answered `result_unknown` once and not handled again.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from zalo_order_assistant.channels.voice.client import ApiError
from zalo_order_assistant.channels.voice.command import Command
from zalo_order_assistant.channels.voice.event import CHANNEL, to_event
from zalo_order_assistant.channels.voice.ports import CommandSource
from zalo_order_assistant.events import FailureKind
from zalo_order_assistant.intake_queue.port import DEAD_LETTER, IntakeQueue, Record, State
from zalo_order_assistant.shared.trace_context import new_traceparent, trace_id

log = logging.getLogger(__name__)

RESULT_UNKNOWN = "result_unknown"
ANSWERED_BEFORE = "answered before"
# A Voice Command API older than 1.1.0 refuses `result_unknown` with 422; this plain failure is the answer it accepts,
# so the board does not stay on "working" (order-intake 3.8).
RESULT_UNKNOWN_FALLBACK = {"error": "order_api_error", "detail": RESULT_UNKNOWN}


def answer(rec: Record) -> tuple[str, dict[str, Any]]:
    """The `PATCH` body for a settled voice event: the handler's own answer, or one for a dead letter."""
    outcome = rec.outcome
    assert outcome is not None
    if outcome.result is not None:
        return outcome.status, outcome.result
    if rec.sent:  # given up after a POST whose answer never came: the line may be stored (3.8)
        return "failed", {"error": RESULT_UNKNOWN}
    return "failed", {"error": "assistant_error", "detail": outcome.reason or outcome.status or DEAD_LETTER}


class VoiceChannel:
    def __init__(
        self,
        queue: IntakeQueue,
        source: CommandSource,
        *,
        clock: Callable[[], float] = time.time,
        lease_seconds: float = 120.0,
        ack_reserve_seconds: float = 15.0,
    ) -> None:
        self._queue, self._source, self._clock = queue, source, clock
        self._budget = lease_seconds - ack_reserve_seconds
        self._unacked: dict[str, Record] = {}
        self.answers = threading.Event()  # set when there is an answer to ack: the poller waits on it
        queue.subscribe(CHANNEL, self._on_outcome)

    def holding(self) -> bool:
        """True while a voice event is not closed: then nothing new is claimed (3.5)."""
        s = self._queue.stats().get(CHANNEL)
        return s is not None and (s.open > 0 or s.settled_unclosed > 0)

    def has_open(self) -> bool:
        """True while a voice event waits or is being tried."""
        s = self._queue.stats().get(CHANNEL)
        return s is not None and s.open > 0

    def unacked(self) -> int:
        return len(self._unacked)

    def claim(self) -> Record | None:
        """Claim one command and put it in the queue. None when holding one, or when there is none.
        Raises ApiError when the claim fails."""
        if self.holding():
            return None
        traceparent = new_traceparent()
        command = self._source.claim(traceparent)
        return self.receive(command, traceparent) if command is not None else None

    def receive(self, command: Command, traceparent: str) -> Record:
        """Put a claimed command in the queue, or deal with it as a duplicate."""
        rec, created = self._queue.put(to_event(command, traceparent, self._clock() + self._budget))
        if created:
            log.info("event_put channel=%s id=%s trace_id=%s", CHANNEL, rec.id, trace_id(traceparent))
            return rec
        log.warning("voice_duplicate id=%s state=%s trace_id=%s", rec.id, rec.state, trace_id(traceparent))
        if rec.state is State.SETTLED:
            self._on_outcome(rec)
        elif rec.state is State.CLOSED:
            try:
                self._report(rec.id, "failed", {"error": RESULT_UNKNOWN, "detail": ANSWERED_BEFORE}, traceparent)
            except ApiError as e:  # the lease gives it out again later, and it comes back here
                log.error("voice_report_failed id=%s status=%s trace_id=%s", rec.id, e.status, trace_id(traceparent))
        return rec

    def ack_next(self) -> None:
        """Ack the oldest settled event and close it. Raises ApiError on a failure worth retrying; then the event
        stays settled and held (3.7)."""
        if not self._unacked:
            return
        id_ = next(iter(self._unacked))
        rec = self._queue.get(CHANNEL, id_)
        if rec is None or rec.state is not State.SETTLED:
            del self._unacked[id_]  # closed already
            return
        status, result = answer(rec)
        tp = rec.event.traceparent or new_traceparent()
        try:
            if not self._report(rec.id, status, result, tp):
                log.warning("voice_report_dropped id=%s status=409 trace_id=%s", rec.id, trace_id(tp))
        except ApiError as e:
            if e.kind is FailureKind.SYSTEMIC:
                raise
            log.error("voice_report_failed id=%s status=%s trace_id=%s", rec.id, e.status, trace_id(tp))
        self._queue.close(CHANNEL, rec.id)
        del self._unacked[id_]

    def _report(self, id_: str, status: str, result: dict[str, Any], tp: str) -> bool:
        """`PATCH` the answer. An API older than 1.1.0 refuses `result_unknown` (422): send the plain failure."""
        try:
            return self._source.finish(id_, status, result, tp)
        except ApiError as e:
            if e.status != 422 or result.get("error") != RESULT_UNKNOWN:
                raise
            log.warning("voice_result_unknown_refused id=%s status=422 trace_id=%s", id_, trace_id(tp))
            return self._source.finish(id_, status, RESULT_UNKNOWN_FALLBACK, tp)

    def _on_outcome(self, rec: Record) -> None:
        self._unacked.setdefault(rec.id, rec)
        self.answers.set()

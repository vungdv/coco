"""The voice adapter: claims the chef's commands from the Voice Command API and enqueues them, and sends each outcome
the Order Assistant publishes back to the API with `PATCH` (ADR-0019 step 2, ADR-0021; order-intake 2.design.md "Voice
channel").

ADR-0019 rule 1: it only carries. It never reads the transcript; it maps an outcome to the API's answer. It is a
producer of `inbox.voice` and the consumer of `replies.voice`.

- Back-pressure (3.5): it claims nothing while `inbox.voice` or `replies.voice` holds an event, so one command is held
  at a time, and an answer that keeps failing holds only this channel (3.7). The Zalo consumer goes on.
- The deadline (3.2): each event carries the time by which it must be settled, the claim's lease less a reserve for
  the answer, so the board gets its answer before the lease gives the command out again.
- Duplicates (3.9): a command the queue already knows was answered before, and its result is gone, so it is answered
  `result_unknown` once and not handled again.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from zalo_order_assistant.channels.voice.client import ApiError
from zalo_order_assistant.channels.voice.ports import CommandSource
from zalo_order_assistant.contracts.outcome import from_event
from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.contracts.queues import REPLIES_VOICE, inbox
from zalo_order_assistant.contracts.voice_command import CHANNEL, RESULT_UNKNOWN, Command, to_event
from zalo_order_assistant.events import FailureKind
from zalo_order_assistant.intake_queue import EventQueue
from zalo_order_assistant.shared.trace_context import new_traceparent, trace_id

log = logging.getLogger(__name__)

INBOX = inbox(CHANNEL)
ANSWERED_BEFORE = "answered before"
ASSISTANT_ERROR = "assistant_error"
# A Voice Command API older than 1.1.0 refuses `result_unknown` with 422; this plain failure is the answer it accepts,
# so the board does not stay on "working" (order-intake 3.8).
RESULT_UNKNOWN_FALLBACK = {"error": "order_api_error", "detail": RESULT_UNKNOWN}


class VoiceChannel:
    def __init__(
        self,
        queue: EventQueue,
        source: CommandSource,
        *,
        clock: Callable[[], float] = time.time,
        lease_seconds: float = 120.0,
        ack_reserve_seconds: float = 15.0,
    ) -> None:
        self._queue, self._source, self._clock = queue, source, clock
        self._budget = lease_seconds - ack_reserve_seconds

    def holding(self) -> bool:
        """True while a command waits, is being tried, or has an answer the board has not got: then nothing new is
        claimed (3.5)."""
        return self._queue.depth(INBOX) + self._queue.depth(REPLIES_VOICE) > 0

    def claim(self) -> bool:
        """Claim one command and enqueue it. False when holding one, or when there is none.
        Raises ApiError when the claim fails."""
        if self.holding():
            return False
        traceparent = new_traceparent()
        command = self._source.claim(traceparent)
        if command is None:
            return False
        self.receive(command, traceparent)
        return True

    def receive(self, command: Command, traceparent: str) -> None:
        """Enqueue a claimed command, or deal with it as a duplicate."""
        if self._queue.enqueue(INBOX, to_event(command, traceparent, self._clock() + self._budget)):
            log.info("event_put channel=%s id=%s trace_id=%s", CHANNEL, command.id, trace_id(traceparent))
            return
        log.warning("voice_duplicate id=%s trace_id=%s", command.id, trace_id(traceparent))
        try:
            self._report(command.id, "failed", {"error": RESULT_UNKNOWN, "detail": ANSWERED_BEFORE}, traceparent)
        except ApiError as e:  # the lease gives it out again later, and it comes back here
            log.error("voice_report_failed id=%s status=%s trace_id=%s", command.id, e.status, trace_id(traceparent))

    def answer_next(self, wait: float = 0) -> bool:
        """Send the next outcome that is due to the API, waiting up to `wait` seconds for one. False when none came.
        Raises ApiError on a failure worth retrying; then the outcome stays queued and held (3.7)."""
        d = self._queue.dequeue([REPLIES_VOICE], wait=wait)
        if d is None:
            return False
        tp = d.event.traceparent or new_traceparent()
        try:
            reported = from_event(d.event)
        except ValueError:  # not an outcome: nothing to send, and it must not hold the channel
            log.error("voice_reply_invalid id=%s trace_id=%s", d.event.id, trace_id(tp))
            self._queue.ack(d)
            return True
        outcome = reported.outcome
        status = "done" if outcome.status is OutcomeStatus.DONE else "failed"
        result = outcome.result or {"error": ASSISTANT_ERROR, "detail": outcome.reason or outcome.status.value}
        try:
            if not self._report(reported.key, status, result, tp):
                log.warning("voice_report_dropped id=%s status=409 trace_id=%s", reported.key, trace_id(tp))
        except ApiError as e:
            if e.kind is FailureKind.SYSTEMIC:
                self._queue.nack(d, count_attempt=False)  # the caller waits and asks again
                raise
            log.error("voice_report_failed id=%s status=%s trace_id=%s", reported.key, e.status, trace_id(tp))
        self._queue.ack(d)
        return True

    def _report(self, id_: str, status: str, result: dict[str, Any], tp: str) -> bool:
        """`PATCH` the answer. An API older than 1.1.0 refuses `result_unknown` (422): send the plain failure."""
        try:
            return self._source.finish(id_, status, result, tp)
        except ApiError as e:
            if e.status != 422 or result.get("error") != RESULT_UNKNOWN:
                raise
            log.warning("voice_result_unknown_refused id=%s status=422 trace_id=%s", id_, trace_id(tp))
            return self._source.finish(id_, status, RESULT_UNKNOWN_FALLBACK, tp)

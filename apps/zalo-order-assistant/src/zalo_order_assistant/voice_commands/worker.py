"""The voice lane's facade (AGENTS.md P3.3; ADR-0019 step 2): the same `VoiceWorker` as before, now delegating to
the voice channel (claim and ack) and the voice handler (one try at a time), through the intake queue.

One thread, one command at a time (spec v3 §5.1, 7.7): ack what is settled, take the voice event that is due and try
it, wait for its retry, and claim the next command only when nothing voice is held (order-intake 3.5). The Zalo
consumer takes only Zalo events, so the two share the queue's one lane (order-intake 3.3).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from zalo_order_assistant.channels.voice.channel import VoiceChannel
from zalo_order_assistant.channels.voice.event import CHANNEL
from zalo_order_assistant.events import FailureKind
from zalo_order_assistant.intake_queue.memory import InMemoryIntakeQueue
from zalo_order_assistant.intake_queue.port import IntakeQueue, StateError
from zalo_order_assistant.voice_commands.client import ApiError
from zalo_order_assistant.voice_commands.handler import BASE_BACKOFF_SECONDS, VoiceHandler
from zalo_order_assistant.voice_commands.ports import CommandSource, LinePublisher, Parser

log = logging.getLogger(__name__)
T = TypeVar("T")


class _Stopped(Exception):
    pass


@dataclass(frozen=True)
class WorkerConfig:
    poll_seconds: float = 2.0
    max_attempts: int = 5
    max_backoff_seconds: float = 60.0
    lease_seconds: float = 120.0  # `interval '2 minutes'` in claim_voice_command()
    ack_reserve_seconds: float = 15.0  # kept back from the lease for the ack
    due_check_seconds: float = 0.5  # how often a held event that is not yet due is looked at again


class VoiceWorker:
    def __init__(
        self,
        source: CommandSource,
        parser: Parser,
        publisher: LinePublisher,
        config: WorkerConfig | None = None,
        *,
        on_status: Callable[[str], None] | None = None,
        wait: Callable[[float], bool] | None = None,
        queue: IntakeQueue | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._cfg = config or WorkerConfig()
        self._on_status = on_status
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait  # returns True when asked to stop
        self._state = ""
        self._thread: threading.Thread | None = None
        self._queue = (
            queue if queue is not None else InMemoryIntakeQueue(max_attempts=self._cfg.max_attempts, clock=clock)
        )
        self._clock = clock
        self._channel = VoiceChannel(
            self._queue,
            source,
            clock=clock,
            lease_seconds=self._cfg.lease_seconds,
            ack_reserve_seconds=self._cfg.ack_reserve_seconds,
        )
        self._handler = VoiceHandler(
            self._queue,
            parser,
            publisher,
            clock=clock,
            max_backoff_seconds=self._cfg.max_backoff_seconds,
            set_state=self._set_state,
        )

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="voice", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop between tries. If a try is still running after `timeout` (a slow model call), its event goes back
        to the queue with no try counted, as the Coordinator does on a clean stop (order-intake 1.3); a late result
        of that try is refused by the queue, and a line it sent is sent again under the same key next time."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
            current = self._handler.current
            if self._thread.is_alive() and current is not None:
                try:
                    self._queue.release(CHANNEL, current, delay=0, count_attempt=False)
                    log.info("voice_stopped_mid_try id=%s", current)
                except StateError:
                    pass  # it settled meanwhile

    def run(self) -> None:
        try:
            while not self._stop.is_set():
                if not self.run_once() and self._wait(self._cfg.poll_seconds):
                    break
        except _Stopped:
            pass  # a waiting command stays `queued` in the queue, with no try counted; the next start goes on

    def run_once(self) -> bool:
        """Finish what the voice lane holds, or claim one command and finish it. False when there was nothing."""
        if self._drain():
            return True
        try:
            claimed = self._until_up(self._channel.claim)
        except ApiError as e:  # permanent: nothing to hold, try again at the next poll
            log.error("voice_claim_failed reason=%s status=%s", e.reason, e.status)
            return False
        self._set_state("OK")
        if claimed is None:
            return False
        self._drain()
        return True

    def _drain(self) -> bool:
        """Ack, take and try, and wait for retries, until no voice event is held. True when anything was done."""
        did = False
        while True:
            if self._channel.unacked():  # an answer goes out even when stopping; a failing one waits for the next start
                self._until_up(self._channel.ack_next)
            elif self._stop.is_set():
                raise _Stopped  # no new try once asked to stop
            elif (rec := self._queue.take(CHANNEL)) is not None:
                delay = self._handler.handle(rec)
                if delay:
                    self._sleep(delay)
            elif self._channel.has_open():  # waiting for its retry (after a restart, or a wait cut short)
                self._sleep(self._cfg.due_check_seconds)
                continue
            else:
                return did
            did = True

    def _until_up(self, call: Callable[[], T]) -> T:
        tries = 0
        while True:
            try:
                return call()
            except ApiError as e:
                if e.kind is not FailureKind.SYSTEMIC:
                    raise
                self._set_state("PUBLISHER_UNAUTHORIZED" if e.status in (401, 403) else "PUBLISHER_UNAVAILABLE")
                tries += 1
                self._sleep(min(BASE_BACKOFF_SECONDS * 2 ** (tries - 1), self._cfg.max_backoff_seconds))

    def _sleep(self, seconds: float) -> None:
        if self._wait(seconds):
            raise _Stopped

    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            if self._on_status:
                self._on_status(f"voice={state}")

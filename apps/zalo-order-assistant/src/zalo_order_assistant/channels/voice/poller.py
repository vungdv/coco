"""The voice channel's own thread: claim a command when none is held, ack each settled one (order-intake
2.design.md "Voice channel"). It is to voice what the Zalo reader is to Zalo: it only carries. The Order Assistant
takes and handles the command.

- An answer that is due goes out first, also when stopping; one that keeps failing waits for the next start (3.6, 3.7).
- Claim and ack are retried with the Assistant's one retry policy while the failure is systemic.
- Nothing is claimed while a command is held, so one is held at a time (3.5).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import TypeVar

from zalo_order_assistant.channels.voice.channel import VoiceChannel
from zalo_order_assistant.channels.voice.client import ApiError
from zalo_order_assistant.events import FailureKind
from zalo_order_assistant.shared.retry import RetryPolicy

log = logging.getLogger(__name__)
T = TypeVar("T")


class Stopped(Exception):
    """Asked to stop while waiting."""


class VoicePoller:
    def __init__(
        self,
        channel: VoiceChannel,
        *,
        wake: Callable[[], None] = lambda: None,
        set_state: Callable[[str], None] = lambda _: None,
        retry: RetryPolicy | None = None,
        poll_seconds: float = 2.0,
        held_check_seconds: float = 0.5,
        wait: Callable[[float], bool] | None = None,
    ) -> None:
        """`wake` tells the consumer that a command was put. `wait`, for tests, replaces every wait: it returns True
        when asked to stop."""
        self.channel = channel
        self._wake, self._set_state = wake, set_state
        self._retry = retry or RetryPolicy()
        self._poll_seconds, self._held_check_seconds = poll_seconds, held_check_seconds
        self._stopping = threading.Event()
        self._wait = wait
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="voice", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stopping.set()
        self.channel.answers.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    @property
    def stopping(self) -> bool:
        return self._stopping.is_set()

    def run(self) -> None:
        try:
            while (idle := self.turn()) is not None:
                if idle:
                    self._idle(idle)
        except Stopped:
            pass  # a held command stays in the queue, with no try counted; the next start goes on

    def turn(self) -> float | None:
        """One turn of the loop, without its idle wait: send the answer that is due, else claim when nothing is held.
        Returns how long to idle before the next turn (0: not at all), or None to end. It waits only between the tries
        of a failing claim or ack, and then may raise Stopped."""
        self.channel.answers.clear()  # before looking: an answer that arrives from here on ends the idle wait
        if self.ack():
            return 0.0
        if self._stopping.is_set():
            return None
        if self.channel.holding():  # the Order Assistant has it: wait for its outcome
            return self._held_check_seconds
        return 0.0 if self.claim() else self._poll_seconds

    def ack(self) -> bool:
        """Send the oldest answer that is due and close its event. False when none is due."""
        if not self.channel.unacked():
            return False
        self._until_up(self.channel.ack_next)
        return True

    def claim(self) -> bool:
        """Claim one command into the queue. False when there was none, or the claim failed for good."""
        try:
            claimed = self._until_up(self.channel.claim)
        except ApiError as e:  # permanent: nothing to hold, try again at the next poll
            log.error("voice_claim_failed reason=%s status=%s", e.reason, e.status)
            return False
        self._set_state("OK")
        if claimed is None:
            return False
        self._wake()
        return True

    def sleep(self, seconds: float) -> None:
        if self._wait(seconds) if self._wait else self._stopping.wait(seconds):
            raise Stopped

    def _idle(self, seconds: float) -> None:
        """Wait, but not past an answer that becomes due."""
        if self._wait:
            self.sleep(seconds)
        else:
            self.channel.answers.wait(seconds)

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
                self.sleep(self._retry.delay(tries))

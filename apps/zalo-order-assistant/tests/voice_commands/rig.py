"""The voice lane for tests, built from the production parts: the intake queue, the voice channel and its poller, the
`voice` intent, the Order Assistant and its runner. Only the Voice Command API, the model and the Order API are fakes.

`run_once` drives the same parts in one thread, so a fake clock can stand for every wait: ack what is settled, try the
voice event that is due, wait for its retry, and claim only when nothing voice is held. `start` and `stop` run the
production threads. Test support only.
"""

from __future__ import annotations

import threading
import time

from zalo_order_assistant.channels.voice import VoiceChannel, VoicePoller
from zalo_order_assistant.channels.voice.poller import Stopped
from zalo_order_assistant.intake_queue import InMemoryIntakeQueue
from zalo_order_assistant.order_assistant import OrderAssistant, Runner
from zalo_order_assistant.order_assistant.status import LaneStatus
from zalo_order_assistant.order_assistant.voice import VoiceIntent
from zalo_order_assistant.order_assistant.voice.model import Parsed
from zalo_order_assistant.order_assistant.voice.prompt import VoiceAnswer
from zalo_order_assistant.shared.retry import RetryPolicy

POLL_SECONDS = 2.0
HELD_CHECK_SECONDS = 0.5


class ScriptedModel:
    """The `AnswerModel` port over a test's `read(transcript, timeout)`, which returns the command it understood
    (`Parsed`), the reason there is none, or raises the model's failure."""

    def __init__(self, model) -> None:
        self.model = model

    def ask(self, intent, instructions, prompt, *, timeout=None):
        transcript = prompt.removeprefix("COMMAND (data):\n<<<\n").removesuffix("\n>>>")
        read = self.model.read(transcript, timeout)
        if isinstance(read, str):
            return VoiceAnswer(tool="not_a_command", reason=read)
        assert isinstance(read, Parsed)
        return VoiceAnswer(tool="kitchen_command", customer=read.customer, op=read.op, qty=read.qty)


class VoiceRig:
    def __init__(
        self,
        source,
        model,
        publisher,
        *,
        max_attempts: int = 5,
        on_status=None,
        wait=None,
        queue=None,
        clock=time.time,
    ) -> None:
        self.queue = queue if queue is not None else InMemoryIntakeQueue(max_attempts=max_attempts, clock=clock)
        status = LaneStatus("voice", on_status)
        intent = VoiceIntent(ScriptedModel(model), status)
        self.channel = VoiceChannel(self.queue, source, clock=clock)
        self.assistant = OrderAssistant(  # only the voice intent here, so Zalo events are left alone
            self.queue, [intent], publisher, retry=RetryPolicy(), skip=("zalo",), clock=clock
        )
        self.runner = Runner(self.assistant, statuses=[status], tick_seconds=0.01)
        self.poller = VoicePoller(
            self.channel, wake=self.runner.wake, set_state=status.set, retry=RetryPolicy(), wait=wait
        )
        self._wait = wait
        self._main: threading.Thread | None = None

    # --- one thread ---------------------------------------------------------------------------------------------------

    def run_once(self) -> bool:
        """Finish what the voice lane holds, or claim one command and finish it. False when there was nothing."""
        if self._drain():
            return True
        if not self.poller.claim():
            return False
        self._drain()
        return True

    def run(self) -> None:
        try:
            while not self.poller.stopping:
                if not self.run_once():
                    self.poller.sleep(POLL_SECONDS)
        except Stopped:
            pass

    def _drain(self) -> bool:
        did = False
        while True:
            if self.channel.unacked():
                self.poller.ack()
            elif self.poller.stopping:
                raise Stopped
            elif self.assistant.step():
                if delay := self.assistant.due_in():
                    self.poller.sleep(delay)
            elif self.channel.has_open():
                self.poller.sleep(self.assistant.due_in() or HELD_CHECK_SECONDS)
                continue
            else:
                return did
            did = True

    # --- the production threads ---------------------------------------------------------------------------------------

    def start(self) -> None:
        self.poller.start()
        self._main = threading.Thread(target=self.runner.run, name="assistant", daemon=True)
        self._main.start()

    def stop(self, timeout: float = 5.0) -> None:
        self.runner.stop_timeout_seconds = timeout
        self.runner.stop()
        if self._main:
            self._main.join(timeout + 5)
        self.poller.stop()

    @property
    def worker_thread(self) -> threading.Thread:
        assert self.runner.worker_thread is not None
        return self.runner.worker_thread

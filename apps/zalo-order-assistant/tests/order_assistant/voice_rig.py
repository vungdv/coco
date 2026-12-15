"""The voice lane for tests, built from the production parts: the event queue, the voice adapter and its poller, the
`voice` intent, the Order Assistant, its journal and its runner. Only the Voice Command API, the model and the Order
API are fakes.

The loop is the production one: `run` is `VoicePoller.run`, and `run_once` takes its turns (`VoicePoller.turn`), so
what is answered, claimed or waited for is decided there and nowhere else. In one thread, the poller's waits are the
Order Assistant's turn, and a fake clock can stand for every wait. `start` and `stop` run the production threads. Test
support only.
"""

from __future__ import annotations

import threading
import time

from zalo_order_assistant.channels.voice import VoiceChannel, VoicePoller
from zalo_order_assistant.channels.voice.poller import Stopped
from zalo_order_assistant.intake_queue.testing import InMemoryEventQueue
from zalo_order_assistant.journal import Journal, MemoryJournalStore
from zalo_order_assistant.order_assistant import OrderAssistant, Runner
from zalo_order_assistant.order_assistant.status import LaneStatus
from zalo_order_assistant.order_assistant.voice import VoiceIntent
from zalo_order_assistant.order_assistant.voice.prompt import VoiceAnswer
from zalo_order_assistant.order_assistant.voice.types import Parsed
from zalo_order_assistant.shared.retry import RetryPolicy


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
        self.queue = queue if queue is not None else InMemoryEventQueue(clock=clock)
        self.journal = MemoryJournalStore()
        status = LaneStatus("voice", on_status)
        intent = VoiceIntent(ScriptedModel(model), status)
        self.channel = VoiceChannel(self.queue, source, clock=clock)
        self.assistant = OrderAssistant(  # only the voice intent here, so Zalo events are left alone
            self.queue,
            [intent],
            publisher,
            Journal(self.queue, self.journal, clock=clock),
            max_attempts=max_attempts,
            retry=RetryPolicy(),
            clock=clock,
        )
        self.runner = Runner(self.assistant, statuses=[status], tick_seconds=0.01)
        self._status, self._wait = status, wait
        self.poller = self._poller(wait=self._worker_turn)
        self._main: threading.Thread | None = None

    def _poller(self, wait) -> VoicePoller:
        return VoicePoller(self.channel, set_state=self._status.set, retry=RetryPolicy(), wait=wait)

    # --- one thread ---------------------------------------------------------------------------------------------------

    def run(self) -> None:
        self.poller.run()

    def run_once(self) -> bool:
        """Turns of the production loop until one command is answered and closed. False when there was none."""
        did = False
        try:
            while True:
                if did and not self.channel.holding():
                    return True
                holding = self.channel.holding()
                idle = self.poller.turn()
                assert idle is not None, "asked to stop"
                if not idle:
                    did = True
                elif not holding:  # the claim brought nothing
                    return did
                else:
                    self.poller.sleep(idle)
        except Stopped:
            return did

    def _worker_turn(self, seconds: float) -> bool:
        """The poller's wait. While a command is open this is when the Order Assistant runs: it tries what is due, and
        the wait is then the one until its retry. True when asked to stop."""
        if self.queue.depth("inbox.voice") and not self.poller.stopping:
            tried = self.assistant.step()
            seconds = self.queue.due_in("inbox.voice") or (0.0 if tried else seconds)
        if not seconds:
            return self.poller.stopping
        return self._wait(seconds) if self._wait else False

    # --- the production threads ---------------------------------------------------------------------------------------

    def start(self) -> None:
        self.poller = self._poller(wait=self._wait)  # real threads: the runner's is the worker's turn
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

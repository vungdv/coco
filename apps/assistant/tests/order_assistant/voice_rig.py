"""The voice lane for tests, built from the production parts: the event queue, the `voice` intent, the Order Assistant,
its journal and its runner. Only the board, the model and the Order API are fakes.

The board is a `source` with `claim(traceparent)`, which gives the next command the chef spoke, and `finish(id, status,
result, traceparent)`, which takes the answer. The rig plays what `send_voice_command` does in the database (it
publishes a command as the event the database makes) and what the browser does with an answer (it reads the outcome
from the reply queue and hands it to `finish`), so a test says what the chef said and reads what the chef was told.
In one thread, the Order Assistant's turn is `run_once`, and a fake clock can stand for every wait. `start` and `stop`
run the production runner thread. Test support only.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from assistant.contracts.outcome import from_event
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.contracts.voice_command import COMMAND_V1, SOURCE, Command
from assistant.intake_queue import CloudEvent
from assistant.intake_queue.testing import InMemoryEventQueue
from assistant.journal import Journal, MemoryJournalStore
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.status import LaneStatus
from assistant.order_assistant.voice import VoiceIntent
from assistant.order_assistant.voice.prompt import VoiceAnswer
from assistant.order_assistant.voice.types import Parsed
from assistant.shared.retry import RetryPolicy
from assistant.shared.trace_context import new_traceparent

INBOX = "inbox.voice"
REPLIES = "replies.voice"  # the chef's reply queue; in production it is `replies.voice.<user id>`
BUDGET_SECONDS = 105.0  # the deadline `send_voice_command` gives a command
ASSISTANT_ERROR = "assistant_error"


def voice_event(c: Command, traceparent: str, deadline: float) -> CloudEvent:
    """A command as `send_voice_command` stores it."""
    orders: list[dict[str, Any]] = [
        {
            "customer_id": o.customer_id,
            "customer_name": o.customer_name,
            "quantity": o.quantity,
            "delivered": o.delivered,
        }
        for o in c.orders
    ]
    return CloudEvent(
        id=c.id,
        source=SOURCE,
        type=COMMAND_V1,
        time=c.created_at,
        traceparent=traceparent,
        replyto=REPLIES,
        data={"transcript": c.transcript, "delivery_date": c.delivery_date, "orders": orders, "deadline": deadline},
    )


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
        self.queue = queue if queue is not None else InMemoryEventQueue()
        self.journal = MemoryJournalStore()
        self.source, self._clock = source, clock
        status = LaneStatus("voice", on_status)
        intent = VoiceIntent(ScriptedModel(model), status)
        self.assistant = OrderAssistant(  # only the voice intent here, so Zalo events are left alone
            [intent],
            publisher,
            Journal(self.queue, self.journal, clock=clock),
            max_attempts=max_attempts,
            retry=RetryPolicy(),
            clock=clock,
        )
        self.runner = Runner(
            self.queue, self.assistant, statuses=[status], tick_seconds=0.01, sleep=self._retry_wait if wait else None
        )  # the retry's wait is the clock's
        self._wait = wait
        self._stopped = False
        self._main: threading.Thread | None = None
        self._board_stop = threading.Event()

    # --- the board ----------------------------------------------------------------------------------------------------

    def holding(self) -> bool:
        """True while a command waits, is being tried, or has an answer the board has not read."""
        return self.queue.depth(INBOX) + self.queue.depth(REPLIES) > 0

    def send(self) -> bool:
        """The chef speaks: the next command of the source goes into the queue. False when holding one, or none."""
        if self.holding():
            return False
        traceparent = new_traceparent()
        command = self.source.claim(traceparent)
        if command is None:
            return False
        self.queue.publish(INBOX, voice_event(command, traceparent, self._clock() + BUDGET_SECONDS))
        return True

    def read_answer(self) -> bool:
        """The browser reads an answer from the reply queue and gives it to the source. False when there was none."""
        d = self.queue.consume([REPLIES])
        if d is None:
            return False
        reported = from_event(d)
        outcome = reported.outcome
        status = "done" if outcome.status is OutcomeStatus.DONE else "failed"
        result = outcome.result or {"error": ASSISTANT_ERROR, "detail": outcome.reason or outcome.status.value}
        self.source.finish(reported.key, status, result, d.traceparent or new_traceparent())
        self.queue.ack(d)
        return True

    # --- one thread ---------------------------------------------------------------------------------------------------

    def run(self) -> None:
        """Turns until nothing is left to do, or a wait is the order to stop."""
        while not self._stopped and self._turn():
            pass

    def run_once(self) -> bool:
        """One command: spoken, handled and answered. False when there was none."""
        if not self.send() and not self.holding():
            return False
        self._turn()
        return True

    def _turn(self) -> bool:
        """What the Order Assistant and the board do next. False when there was nothing."""
        did = self.send()
        while self.queue.depth(INBOX) and not self._stopped:
            if not self.runner.step():
                break
            did = True
        while self.read_answer():
            did = True
        return did

    def _retry_wait(self, seconds: float) -> None:
        """The runner's wait before a retry: the test's wait, which may be the order to stop."""
        if self._wait(seconds):
            self._stopped = True

    # --- the production threads ---------------------------------------------------------------------------------------

    def start(self) -> None:
        self.send()
        self._main = threading.Thread(target=self.runner.run, name="assistant", daemon=True)
        self._main.start()
        self._board = threading.Thread(target=self._read_answers, name="board", daemon=True)
        self._board.start()

    def _read_answers(self) -> None:
        while not self._board_stop.is_set():
            if not self.read_answer():
                self._board_stop.wait(0.01)

    def stop(self, timeout: float = 5.0) -> None:
        self.runner.stop_timeout_seconds = timeout
        self.runner.stop()
        if self._main:
            self._main.join(timeout + 5)
        self._board_stop.set()

    @property
    def worker_thread(self) -> threading.Thread:
        assert self.runner.worker_thread is not None
        return self.runner.worker_thread

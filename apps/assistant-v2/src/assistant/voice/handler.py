"""What the Assistant does with a decision about a spoken command: it adds the command's order line to the order book,
then answers the chef at the event's `replyto`
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.3)."""

import time
from collections.abc import Callable
from typing import get_args

from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.event_queue import EventQueue
from assistant.handled import Handled, Outcome, Status
from assistant.order_book import OrderBook
from assistant.question import Question
from assistant.voice.command import Command, read_command
from assistant.voice.lines import order_line
from assistant.voice.outcome import Done, Error, Failed, outcome_event
from assistant.voice.outcome import Outcome as Answer
from assistant.voice.question import question


def _status(error: Error) -> Status:
    return "not_applied" if error == "no_open_order" else "failed"


class VoiceHandler:
    intent = "voice"
    version = 1  # raise it when the guard, the prompt, the answers or the lines of a spoken command change

    channel = "voice"
    outcomes = (
        Outcome("done", None, "order"),
        Outcome("done", None, "replay"),
        *(Outcome(_status(error), error, "none") for error in get_args(Error)),
    )

    def __init__(self, order_book: OrderBook, queue: EventQueue, clock: Callable[[], float] = time.time) -> None:
        self._order_book = order_book
        self._queue = queue
        self._clock = clock  # the Unix time now

    def question(self, event: CloudEvent) -> Question:
        return question(event)

    def too_late(self, event: CloudEvent) -> Handled | None:
        """Answer a command that is past its deadline, before the model is asked: while the model is down, the command
        would else never get its answer. Raises when the answer cannot be published."""
        try:
            command = read_command(event)
        except ValueError:
            return None  # the turn says what is wrong with it
        if self._clock() < command.deadline:
            return None
        return self._answer(event, Failed("result_unknown", "deadline"))

    def handle(self, event: CloudEvent, decision: Decision) -> Handled:
        """Carry out the command and answer the chef. Raises when the order book does not take the line or the answer
        cannot be published: the command is then tried again until its deadline."""
        try:
            command = read_command(event)
        except ValueError:
            return self._answer(event, Failed("assistant_error", "invalid event"))
        return self._answer(event, self._carry_out(command, decision))

    def no_answer(self, event: CloudEvent) -> Handled:
        """The model's answer was no decision, or the event cannot be read: nothing changes, and the chef is told."""
        try:
            read_command(event)
        except ValueError:
            return self._answer(event, Failed("assistant_error", "invalid event"))
        return self._answer(event, Failed("not_understood", "invalid output"))

    def _carry_out(self, command: Command, decision: Decision) -> Answer:
        line = order_line(command, decision)
        if isinstance(line, Failed):
            return line
        # Too late to change an order: the chef may have changed it by hand since. An earlier run may have added the
        # line and died before it answered, and nothing here can tell, so the chef is asked to check (order-intake 3.8).
        if self._clock() >= command.deadline:
            return Failed("result_unknown", "deadline")
        applied = self._order_book.add_line(line)
        match applied.result:
            case "stored" | "replay":
                return Done(line, applied)
            case "not applied":  # 4.6
                return Failed("no_open_order")
            case "conflict":
                return Failed("order_api_error", "conflict")

    def _answer(self, event: CloudEvent, outcome: Answer) -> Handled:
        """Publish the outcome to the queue that wants it. What is returned leaves out the outcome's detail and
        candidates, which can be names."""
        answered = event.replyto is not None
        if event.replyto is not None:
            self._queue.publish(event.replyto, outcome_event(event, outcome))
        if isinstance(outcome, Done):
            return Handled("done", applied=outcome.applied, answered=answered)
        return Handled(_status(outcome.error), outcome.error, answered=answered)

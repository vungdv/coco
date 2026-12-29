"""What the model is asked about one event, and the guard around it. Each kind of event makes its own question, in its
own package (preorder/question.py, voice/question.py), and the turn asks it (assistant.turn)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from pydantic_ai.output import OutputSpec

from assistant.decision import Blocked, Decision, IgnoreMessage
from assistant.event import CloudEvent
from assistant.order_book import OrderBook


class Guard(Protocol):
    """The guard of one type of event: plain code that decides whether an action is allowed
    (docs/architecture/agent-evals.md, "Layer 1"). Each type of event has its own, in its own package.

    It runs twice for each event: before the model is asked, and on the model's answer. It never asks a model and never
    guesses: what the words do not plainly say is blocked. The rules are those of the current assistant (docs/specs:
    preorder stories 3 and 4, voice-commands story 3)."""

    def before(self, event: CloudEvent) -> Blocked | IgnoreMessage | None:
        """Why the model must not be asked about this event, or None. `Blocked` becomes a note for staff;
        `IgnoreMessage` changes nothing at all."""
        ...

    def after(self, event: CloudEvent, decision: Decision) -> Decision:
        """The decision that may be carried out: the model's, corrected where the words are plain, or `Blocked`."""
        ...


@dataclass(frozen=True)
class Question:
    guard: Guard
    answer: OutputSpec[Decision]
    prompts: Callable[[OrderBook], tuple[str, str]]
    """The instructions and the user message. For a Zalo message it reads the customer's open orders, so the turn asks
    for them only once the guard lets the message through."""


type MakeQuestion = Callable[[CloudEvent], Question]
"""Makes the question about an event. Reads nothing yet. Raises ValueError for an event the agent cannot read."""

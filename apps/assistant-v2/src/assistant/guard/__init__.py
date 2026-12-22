"""The guard: plain code that decides whether an action is allowed (docs/architecture/agent-evals.md, "Layer 1").

It runs twice for each event: before the model is asked, and on the model's answer. It never asks a model and never
guesses: what the words do not plainly say is blocked. The rules are those of the current assistant (docs/specs:
preorder stories 3 and 4, voice-commands story 3).
"""

from assistant import prompt, voice_prompt
from assistant.decision import Blocked, Decision
from assistant.event import CloudEvent
from assistant.guard import voice, zalo


def before(event: CloudEvent) -> Blocked | None:
    """Why the model must not be asked about this event, or None. Raises ValueError for an event nobody can read."""
    match event.type:
        case prompt.ORDER_MESSAGE_V1:
            return zalo.before(event)
        case voice_prompt.COMMAND_V1:
            return voice.before(event)
    raise ValueError(f"the guard does not read {event.type} events")


def after(event: CloudEvent, decision: Decision) -> Decision:
    """The decision that may be carried out: the model's, corrected where the words are plain, or `Blocked`."""
    return zalo.after(event, decision) if event.type == prompt.ORDER_MESSAGE_V1 else voice.after(event, decision)

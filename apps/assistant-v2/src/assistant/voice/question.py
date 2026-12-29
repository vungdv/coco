"""What the model is asked about a spoken command."""

from pydantic_ai import NativeOutput

from assistant.event import CloudEvent
from assistant.question import Question
from assistant.voice import guard, prompt
from assistant.voice.answers import voice_answer


def question(event: CloudEvent) -> Question:
    """Raises ValueError for a command the agent cannot read."""
    prompts = prompt.SYSTEM_PROMPT, prompt.user_prompt(event)  # spoken commands load nothing
    return Question(guard, NativeOutput(voice_answer), lambda _: prompts)

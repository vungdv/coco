"""The question of each kind of event, for a test that runs a turn or a fake handler with either kind."""

from assistant.event import CloudEvent
from assistant.preorder import ZALO_MESSAGE_V1
from assistant.preorder.question import question as preorder_question
from assistant.question import Question
from assistant.voice import COMMAND_V1
from assistant.voice.question import question as voice_question

_QUESTIONS = {ZALO_MESSAGE_V1: preorder_question, COMMAND_V1: voice_question}


def question(event: CloudEvent) -> Question:
    return _QUESTIONS[event.type](event)

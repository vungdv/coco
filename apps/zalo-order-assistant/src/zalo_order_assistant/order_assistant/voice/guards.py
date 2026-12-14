"""The `voice` intent's guards: what is decided before the model sees the transcript (spec v3 §4.3, ADR-0019 rule
5)."""

from __future__ import annotations

from zalo_order_assistant.order_assistant.language.injection import INJECTION, REPLY_WORDS
from zalo_order_assistant.order_assistant.voice.checks import NOT_UNDERSTOOD
from zalo_order_assistant.order_assistant.voice.types import VoiceRejection

MODEL_WORDS = ("kitchen_command", "not_a_command")  # the answer's own names, besides the reply words


def guard(transcript: str) -> VoiceRejection | None:
    text = transcript.strip()
    if not text:
        return VoiceRejection(NOT_UNDERSTOOD, "empty")
    if REPLY_WORDS.search(text) or any(w in text.lower() for w in MODEL_WORDS):
        return VoiceRejection(NOT_UNDERSTOOD, INJECTION)
    return None

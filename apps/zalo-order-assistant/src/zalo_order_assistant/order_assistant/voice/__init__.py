"""The `voice` intent (ADR-0019): guards, prompt and answer type, answer checks, name match, resolver, settings."""

from zalo_order_assistant.order_assistant.voice.config import VoiceConfig
from zalo_order_assistant.order_assistant.voice.intent import VoiceIntent, given_up

__all__ = ["VoiceConfig", "VoiceIntent", "given_up"]

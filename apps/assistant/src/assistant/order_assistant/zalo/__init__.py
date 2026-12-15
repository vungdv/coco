"""The `zalo` intent (ADR-0019): guards, prompt and answer type, answer checks, resolver, settings."""

from assistant.order_assistant.zalo.config import ZaloConfig
from assistant.order_assistant.zalo.intent import ZaloIntent

__all__ = ["ZaloConfig", "ZaloIntent"]

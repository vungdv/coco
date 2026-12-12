"""Model adapter: one port, one client per provider, one router (ADR-0018). Knows HTTP, not orders."""

from zalo_order_assistant.shared.model_adapter.cloudflare import CloudflareChatModel
from zalo_order_assistant.shared.model_adapter.errors import ModelInvalid, ModelTimeout, ModelUnavailable
from zalo_order_assistant.shared.model_adapter.ollama import OllamaChatModel
from zalo_order_assistant.shared.model_adapter.port import ChatModel
from zalo_order_assistant.shared.model_adapter.router import create_chat_model
from zalo_order_assistant.shared.model_adapter.settings import (
    CLOUDFLARE,
    DEFAULT_CLOUDFLARE_MODEL,
    OLLAMA,
    PROVIDERS,
    ModelSettings,
    check_provider,
)

__all__ = [
    "CLOUDFLARE",
    "DEFAULT_CLOUDFLARE_MODEL",
    "OLLAMA",
    "PROVIDERS",
    "ChatModel",
    "CloudflareChatModel",
    "ModelInvalid",
    "ModelSettings",
    "ModelTimeout",
    "ModelUnavailable",
    "OllamaChatModel",
    "check_provider",
    "create_chat_model",
]

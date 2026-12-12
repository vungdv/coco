"""Build the client for a use's settings. No fallback from one provider to the other (ADR-0018)."""

from __future__ import annotations

from zalo_order_assistant.shared.model_adapter.cloudflare import CloudflareChatModel
from zalo_order_assistant.shared.model_adapter.ollama import OllamaChatModel
from zalo_order_assistant.shared.model_adapter.port import ChatModel
from zalo_order_assistant.shared.model_adapter.settings import CLOUDFLARE, OLLAMA, ModelSettings, check_provider


def create_chat_model(settings: ModelSettings) -> ChatModel:
    check_provider(settings.provider, settings.cloudflare_account_id, settings.cloudflare_api_token)
    if settings.provider == OLLAMA:
        return OllamaChatModel(settings.model, settings.ollama_url, settings.timeout)
    if settings.provider == CLOUDFLARE:
        return CloudflareChatModel(
            settings.model, settings.cloudflare_account_id, settings.cloudflare_api_token, settings.timeout
        )
    raise ValueError(f"LLM_PROVIDER: unknown provider {settings.provider!r}")

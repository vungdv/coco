"""Build the runtime for a use's settings. No fallback from one provider to the other (ADR-0018)."""

from __future__ import annotations

from zalo_order_assistant.shared.model_adapter.runtime import ModelRuntime
from zalo_order_assistant.shared.model_adapter.settings import ModelSettings, check_provider


def create_model_runtime(settings: ModelSettings) -> ModelRuntime:
    check_provider(settings.provider, settings.cloudflare_account_id, settings.cloudflare_api_token)
    return ModelRuntime(settings)

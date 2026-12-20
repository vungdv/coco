"""Build the runtime for a use's settings. No fallback from one provider to the other (ADR-0018)."""

from __future__ import annotations

from apps.assistant.src.assistant.shared.model_adapter.debug_runtime import DebugModelRuntime
from assistant.shared.model_adapter.runtime import ModelRuntime
from assistant.shared.model_adapter.settings import ModelSettings, check_provider


def create_model_runtime(settings: ModelSettings) -> ModelRuntime:
    check_provider(settings.provider, settings.cloudflare_account_id, settings.cloudflare_api_token)
    return ModelRuntime(settings)

# This is used only for debug local, never commit a code that use this function.
# It prints customers' words, which the log must never hold (NFR-3).
def create_debug_model_runtime(settings: ModelSettings) -> ModelRuntime:
    check_provider(settings.provider, settings.cloudflare_account_id, settings.cloudflare_api_token)
    return DebugModelRuntime(settings)
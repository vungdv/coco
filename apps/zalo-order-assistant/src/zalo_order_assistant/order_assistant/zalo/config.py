"""The `zalo` intent's settings: its model route and timeout, and the order horizon (spec zalo-intake 9.x)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from zalo_order_assistant.shared.model_adapter import (
    CLOUDFLARE,
    DEFAULT_CLOUDFLARE_MODEL,
    OLLAMA,
    ModelSettings,
    check_provider,
)


@dataclass(frozen=True)
class ZaloConfig:
    provider: str = OLLAMA
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    cloudflare_model: str = DEFAULT_CLOUDFLARE_MODEL
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = field(default="", repr=False)
    timeout_seconds: float = 20.0
    max_days_ahead: int = 31

    def __post_init__(self) -> None:
        check_provider(self.provider, self.cloudflare_account_id, self.cloudflare_api_token)

    @property
    def model(self) -> str:
        """The model of the chosen provider."""
        return self.cloudflare_model if self.provider == CLOUDFLARE else self.ollama_model

    @property
    def model_settings(self) -> ModelSettings:
        return ModelSettings(
            self.provider,
            self.model,
            self.timeout_seconds,
            self.ollama_url,
            self.cloudflare_account_id,
            self.cloudflare_api_token,
        )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ZaloConfig:
        e = os.environ if env is None else env
        d = cls()
        return cls(
            provider=(e.get("LLM_PROVIDER") or d.provider).strip().lower(),
            ollama_url=e.get("OLLAMA_URL") or d.ollama_url,
            ollama_model=e.get("OLLAMA_MODEL") or d.ollama_model,
            cloudflare_model=e.get("CLOUDFLARE_MODEL") or d.cloudflare_model,
            cloudflare_account_id=(e.get("CLOUDFLARE_ACCOUNT_ID") or "").strip(),
            cloudflare_api_token=(e.get("CLOUDFLARE_API_TOKEN") or "").strip(),
            timeout_seconds=float(e.get("LLM_TIMEOUT_SECONDS") or d.timeout_seconds),
            max_days_ahead=int(e.get("MAX_DAYS_AHEAD") or d.max_days_ahead),
        )

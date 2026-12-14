"""The `voice` intent's settings, and the voice channel's claim interval (spec v3 §5.3)."""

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
class VoiceConfig:
    enabled: bool = False  # V12: off by default
    provider: str = OLLAMA  # 9.2: local unless voice is named otherwise, whatever LLM_PROVIDER is
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    cloudflare_model: str = DEFAULT_CLOUDFLARE_MODEL
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = field(default="", repr=False)
    llm_timeout_seconds: float = 15.0
    poll_seconds: float = 2.0

    def __post_init__(self) -> None:
        if self.enabled:  # 9.3: with voice off the voice settings are not read
            check_provider(self.provider, self.cloudflare_account_id, self.cloudflare_api_token, "VOICE_LLM_PROVIDER")

    @property
    def model(self) -> str:
        """The model of the chosen provider."""
        return self.cloudflare_model if self.provider == CLOUDFLARE else self.ollama_model

    @property
    def model_settings(self) -> ModelSettings:
        return ModelSettings(
            self.provider,
            self.model,
            self.llm_timeout_seconds,
            self.ollama_url,
            self.cloudflare_account_id,
            self.cloudflare_api_token,
        )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> VoiceConfig:
        e = os.environ if env is None else env
        d = cls()
        flag = (e.get("VOICE_COMMANDS") or "0").strip().lower()
        if flag not in ("0", "1", "false", "true", "no", "yes", "off", "on"):
            raise ValueError(f"not a boolean: {flag!r}")
        enabled = flag in ("1", "true", "yes", "on")
        if not enabled:
            return cls()
        return cls(
            enabled=True,
            provider=(e.get("VOICE_LLM_PROVIDER") or d.provider).strip().lower(),
            ollama_url=e.get("OLLAMA_URL") or d.ollama_url,
            ollama_model=e.get("VOICE_OLLAMA_MODEL") or e.get("OLLAMA_MODEL") or d.ollama_model,
            cloudflare_model=e.get("VOICE_CLOUDFLARE_MODEL") or e.get("CLOUDFLARE_MODEL") or d.cloudflare_model,
            cloudflare_account_id=(e.get("CLOUDFLARE_ACCOUNT_ID") or "").strip(),
            cloudflare_api_token=(e.get("CLOUDFLARE_API_TOKEN") or "").strip(),
            llm_timeout_seconds=float(e.get("VOICE_LLM_TIMEOUT_SECONDS") or d.llm_timeout_seconds),
            poll_seconds=float(e.get("VOICE_POLL_SECONDS") or d.poll_seconds),
        )

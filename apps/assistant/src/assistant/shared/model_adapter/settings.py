"""One use's model settings, fixed when its client is built, and their validation (spec zalo-intake 9.1-9.4)."""

from __future__ import annotations

from dataclasses import dataclass, field

OLLAMA = "ollama"
CLOUDFLARE = "cloudflare"
PROVIDERS = (OLLAMA, CLOUDFLARE)
DEFAULT_CLOUDFLARE_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"  # a starting point, to be confirmed (task 15)


def check_provider(provider: str, account_id: str, token: str, setting: str = "LLM_PROVIDER") -> str:
    """Return the provider, or raise ValueError naming the setting at fault (9.3, 9.4)."""
    if provider not in PROVIDERS:
        raise ValueError(f"{setting} must be one of {', '.join(PROVIDERS)}, got {provider!r}")
    if provider == CLOUDFLARE:
        for name, value in (("CLOUDFLARE_ACCOUNT_ID", account_id), ("CLOUDFLARE_API_TOKEN", token)):
            if not value:
                raise ValueError(f"{name} is required when {setting}={CLOUDFLARE}")
    return provider


@dataclass(frozen=True)
class ModelSettings:
    provider: str
    model: str
    timeout: float
    ollama_url: str = "http://localhost:11434"
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = field(default="", repr=False)

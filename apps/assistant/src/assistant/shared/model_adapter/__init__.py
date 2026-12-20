"""Model adapter: one runtime per use built from its settings, one router (ADR-0018 as amended by ADR-0019 step 3 and
ADR-0034). Knows providers and HTTP, not orders. What it is asked and answers is `contracts/model.py`."""

import os

# Pydantic AI checks for its own updates over the internet and prints a banner unless told not to. The shop's
# computer sends nothing but the model calls it makes (NFR-1), so both are off before Pydantic AI is imported.
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

from assistant.shared.model_adapter.check import check_model  # noqa: E402
from assistant.shared.model_adapter.router import create_model_runtime  # noqa: E402
from assistant.shared.model_adapter.runtime import ModelRuntime  # noqa: E402
from assistant.shared.model_adapter.settings import (  # noqa: E402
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
    "ModelRuntime",
    "ModelSettings",
    "check_model",
    "check_provider",
    "create_model_runtime",
]

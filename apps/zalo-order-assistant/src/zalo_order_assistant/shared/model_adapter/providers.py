"""Build the runtime's model from one use's settings (ADR-0018 as amended by ADR-0019 step 3).

The only place that knows providers. Both speak the OpenAI chat API:
- local: Ollama's OpenAI-compatible endpoint, `<OLLAMA_URL>/v1/chat/completions`, on the shop's computer (NFR-1);
- hosted: Cloudflare Workers AI, `.../accounts/<id>/ai/v1/chat/completions`, the endpoint used before this step.

Either way the request asks for a JSON object (`response_format: json_object`), as before. Workers AI's model
profile in Pydantic AI does not claim JSON mode for most models, so the hosted profile turns it on, as the client
before this step did (docs/architecture/llm-routing.md "Structured answers").
"""

from __future__ import annotations

import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.cloudflare import CloudflareChatModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.cloudflare import CloudflareProvider
from pydantic_ai.providers.ollama import OllamaProvider

from zalo_order_assistant.shared.model_adapter.settings import CLOUDFLARE, OLLAMA, ModelSettings


def build_model(settings: ModelSettings, http_client: httpx2.AsyncClient | None = None) -> Model:
    """`http_client` replaces the network in tests; the provider's own client is used otherwise."""
    if settings.provider == OLLAMA:
        url = settings.ollama_url.rstrip("/") + "/v1"
        return OpenAIChatModel(settings.model, provider=OllamaProvider(base_url=url, http_client=http_client))
    if settings.provider == CLOUDFLARE:
        provider = CloudflareProvider(
            api_key=settings.cloudflare_api_token,
            account_id=settings.cloudflare_account_id,
            http_client=http_client,
        )
        return CloudflareChatModel(
            settings.model, provider=provider, profile=OpenAIModelProfile(supports_json_object_output=True)
        )
    raise ValueError(f"LLM_PROVIDER: unknown provider {settings.provider!r}")

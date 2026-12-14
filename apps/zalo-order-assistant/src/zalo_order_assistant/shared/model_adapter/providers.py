"""Build the runtime's model from one use's settings (ADR-0018 as amended by ADR-0019 step 3).

The only place that knows providers. Both speak the OpenAI chat API:
- local: Ollama's OpenAI-compatible endpoint, `<OLLAMA_URL>/v1/chat/completions`, on the shop's computer (NFR-1);
- hosted: Cloudflare Workers AI, `.../accounts/<id>/ai/v1/chat/completions`, the endpoint used before this step.

Either way the request asks for a JSON object (`response_format: json_object`), as before. The local request also
sends `reasoning_effort: "none"`, which turns thinking off on this endpoint as `think: false` did on `/api/chat`
(a thinking model such as `qwen3` otherwise thinks past the timeout; others ignore it). Workers AI's model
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
from pydantic_ai.settings import ModelSettings as RequestSettings

from zalo_order_assistant.shared.model_adapter.settings import CLOUDFLARE, OLLAMA, ModelSettings

# Ollama's /v1 ignores `think`; this is how it is told not to think. Not sent to Workers AI.
OLLAMA_NO_THINKING: RequestSettings = {"extra_body": {"reasoning_effort": "none"}}


def build_model(settings: ModelSettings, http_client: httpx2.AsyncClient | None = None) -> Model:
    """`http_client` replaces the network in tests; the provider's own client is used otherwise."""
    if settings.provider == OLLAMA:
        url = settings.ollama_url.rstrip("/") + "/v1"
        try:
            local = OllamaProvider(base_url=url, http_client=http_client)
        except httpx2.InvalidURL:  # e.g. a port that is not a number: refused at start, with the setting named
            raise ValueError("OLLAMA_URL is not a valid address") from None
        return OpenAIChatModel(settings.model, provider=local, settings=OLLAMA_NO_THINKING)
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

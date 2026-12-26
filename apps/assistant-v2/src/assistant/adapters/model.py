"""The local model: Ollama's OpenAI-compatible endpoint, through Pydantic AI
(docs/specs/order-assistant/2.design.md, 4). It turns the library's errors into the failures the worker knows."""

from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelHTTPError,
    ModelNotFoundError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.settings import ModelSettings

from assistant.failures import Failure, InvalidEvent, Unavailable

# The limit of one whole request. It leaves room in the queue's lease of 2 minutes for a read, a write and an ack.
TIMEOUT_SECONDS = 60.0


class _TranslatedModel(WrapperModel):
    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        try:
            return await super().request(messages, model_settings, model_request_parameters)
        except ModelAPIError as error:
            if failure := _failure(error):
                raise failure from None  # the library's message may quote the server's answer
            raise


def ollama_model(url: str, name: str, *, timeout: float = TIMEOUT_SECONDS) -> Model:
    # Only the worker retries: the SDK would send a failed request twice more by itself.
    client = OllamaProvider(base_url=f"{url.rstrip('/')}/v1").client.with_options(max_retries=0)
    settings = ModelSettings(request_timeout=timeout)
    return _TranslatedModel(OpenAIChatModel(name, provider=OllamaProvider(openai_client=client), settings=settings))


def _failure(error: ModelAPIError) -> Failure | None:
    """The failure the worker knows, or None when the error does not say whose fault it is: a `500`, or a model that is
    too slow on this event (preorder 9.8)."""
    match error:
        case ModelContextWindowExceededError():
            return InvalidEvent("model: the event is too long", "model.event_too_long")
        case ModelTimeoutError() if error.phase != "connect":
            return None
        case ModelConnectionError():
            return Unavailable("model: no connection", "model.no_connection")
        case ModelHTTPError(status_code=502 | 503 | 504 as status):
            return Unavailable(f"model: HTTP {status}", f"model.http_{status}")
        case ModelAuthenticationError():
            return Unavailable("model: key refused", "model.key_refused")
        case ModelNotFoundError():
            return Unavailable("model: not found", "model.not_found")
        case ModelQuotaExceededError():
            return Unavailable("model: quota used up", "model.quota_used_up")
        case ModelRateLimitError():
            return Unavailable("model: rate limit", "model.rate_limit")
        case ModelUnavailableError():
            return Unavailable("model: unavailable", "model.unavailable")
    return None

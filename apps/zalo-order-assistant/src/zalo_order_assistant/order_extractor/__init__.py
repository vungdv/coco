"""OrderExtractor colleague: prompt, model provider (local Ollama or Cloudflare), day words and validation.

Runs in-process."""

from zalo_order_assistant.order_extractor.cloudflare import CloudflareLlm
from zalo_order_assistant.order_extractor.extractor import ExtractorConfig, OrderExtractor
from zalo_order_assistant.order_extractor.llm import Llm, OllamaLlm
from zalo_order_assistant.ports import Mediator


def create_extractor(mediator: Mediator, config: ExtractorConfig) -> OrderExtractor:
    llm: Llm
    if config.provider == "cloudflare":
        llm = CloudflareLlm(
            config.cloudflare_model, config.cloudflare_account_id, config.cloudflare_api_token, config.timeout_seconds
        )
    else:
        llm = OllamaLlm(config.ollama_model, config.ollama_url, config.timeout_seconds)
    return OrderExtractor(mediator, llm, max_days_ahead=config.max_days_ahead)


__all__ = ["ExtractorConfig", "OrderExtractor", "OllamaLlm", "CloudflareLlm", "create_extractor"]

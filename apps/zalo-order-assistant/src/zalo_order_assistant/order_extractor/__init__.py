"""OrderExtractor colleague: prompt, answer parser, day words and validation. Runs in-process."""

from zalo_order_assistant.order_extractor.extractor import ExtractorConfig, OrderExtractor
from zalo_order_assistant.order_extractor.llm import ModelLlm
from zalo_order_assistant.ports import Mediator
from zalo_order_assistant.shared.model_adapter import create_model_runtime


def create_extractor(mediator: Mediator, config: ExtractorConfig) -> OrderExtractor:
    llm = ModelLlm(create_model_runtime(config.model_settings))
    return OrderExtractor(mediator, llm, max_days_ahead=config.max_days_ahead)


__all__ = ["ExtractorConfig", "OrderExtractor", "ModelLlm", "create_extractor"]

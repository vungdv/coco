"""What a scripted model answers with: the response the model adapter builds from an answer. Test support only."""

from __future__ import annotations

import json

from assistant.contracts.model import Message, ModelResponse


def wrote(answer: object) -> ModelResponse:
    """The response of a model that wrote this JSON."""
    return ModelResponse((Message("assistant", json.dumps(answer, ensure_ascii=False)),), answer)

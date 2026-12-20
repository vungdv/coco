"""What the Order Assistant's worker calls: the language model and the Order API client.

`app_factory.py` is the only place that picks implementations.
"""

from __future__ import annotations

from typing import Protocol

from assistant.contracts.model import ModelRequest, ModelResponse
from assistant.events import Order, PublishResult


class AnswerModel(Protocol):  # the model adapter, with one use's settings (ADR-0018)
    def ask(self, request: ModelRequest, *, timeout: float | None = None) -> ModelResponse:
        """One request, one response. Raises ModelUnavailable, ModelTimeout or ModelInvalid.

        `timeout` caps this call below the configured timeout (a voice command's time left); None keeps the
        configured one."""
        ...


class LinePublisher(Protocol):  # the Order API client
    def publish_now(
        self, order: Order, traceparent: str | None = None, *, timeout: float | None = None
    ) -> PublishResult:
        """One `POST`. `timeout` caps it below the configured one."""
        ...

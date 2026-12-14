"""The port every use of the language model depends on (ADR-0018, amended by ADR-0019 step 3)."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel

from zalo_order_assistant.shared.model_adapter.query import ModelQuery


class AnswerModel(Protocol):
    def ask[A: BaseModel](
        self, query: ModelQuery[A], instructions: str, prompt: str, *, timeout: float | None = None
    ) -> A:
        """One request, one answer of the query's type. Raises ModelUnavailable, ModelTimeout or ModelInvalid.

        `timeout` caps this call below the configured timeout (a voice command's time left); None keeps the
        configured one."""
        ...

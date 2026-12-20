"""What an intent asks a language model, and what it gets back, for any provider (ADR-0034; docs/specs/order-assistant/
2.design-model-contract.md). The names are those of Open Responses, cut to what every provider supports.

An intent returns a `ModelRequest` and reads a `ModelResponse`. The worker asks the model (`ports.AnswerModel`), and
the model adapter translates to the provider. There are no tools yet: their types come with the first intent that
needs one.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

type JsonSchema = Mapping[str, Any]  # JSON Schema 2020-12

_NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}")  # the narrowest limit of the providers


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    content: str = field(repr=False)  # a customer's or the chef's words: never logged (NFR-3)


@dataclass(frozen=True)
class JsonFormat:
    """The answer is one JSON object of this shape. The instructions must also say "JSON" and describe the object: not
    every provider is told the schema, and only with `strict` does the provider hold the answer to it. Either way the
    intent checks what the answer says."""

    schema: JsonSchema
    strict: bool = False


@dataclass(frozen=True)
class ModelRequest:
    name: str  # the use, "zalo" or "voice": names the span, the log line and the answer's schema
    instructions: str = field(repr=False)  # the system prompt: our words only, never a customer's or the chef's
    input: tuple[Message, ...] = field(repr=False)  # the conversation, oldest first
    output_format: JsonFormat | None = None  # None: plain text

    def __post_init__(self) -> None:
        """Refuse what a provider would refuse, so it fails in a unit test. The messages never hold the text."""
        if not _NAME.fullmatch(self.name):
            raise ValueError(f"request name must match {_NAME.pattern}, got {self.name!r}")
        if not self.input or self.input[-1].role != "user":
            raise ValueError("the last input must be a user message")


@dataclass(frozen=True)
class ModelResponse:
    output: tuple[Message, ...] = field(repr=False)  # what the model wrote, unchanged
    answer: Any = field(default=None, repr=False)  # the JSON object it wrote, when `output_format` asked for one


class ModelError(Exception):
    """A model call that gave no usable answer: one of the three kinds below, the same for every provider (spec
    preorder 9.7-9.9)."""


class ModelUnavailable(ModelError):
    """The provider is not reachable, refuses us, is out of quota or is down: every call would fail alike (SYSTEMIC)."""


class ModelTimeout(ModelError):
    """This call timed out or the provider failed on this input (PER_MESSAGE)."""


class ModelInvalid(ModelError):
    """The provider's answer is unusable (PERMANENT)."""

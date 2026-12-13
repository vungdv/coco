"""The port every use of the language model depends on."""

from __future__ import annotations

from typing import Protocol


class ChatModel(Protocol):
    def chat_json(self, system: str, user: str, *, timeout: float | None = None) -> object:
        """One request, one answer parsed as JSON. Raises ModelUnavailable, ModelTimeout or ModelInvalid.

        `timeout` caps this call below the configured timeout (a voice command's time left); None keeps the
        configured one."""
        ...

"""What the voice channel depends on (spec v3 §5). `main.py` picks the implementation."""

from __future__ import annotations

from typing import Protocol

from zalo_order_assistant.contracts.voice_command import Command


class CommandSource(Protocol):
    """The Voice Command API: claim and ack. Only the voice channel calls it (order-intake slice 2)."""

    def claim(self, traceparent: str) -> Command | None: ...
    def finish(self, command_id: str, status: str, result: dict, traceparent: str) -> bool: ...

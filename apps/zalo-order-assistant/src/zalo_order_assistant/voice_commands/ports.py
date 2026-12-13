"""What the voice handling depends on (spec v3 §5). `main.py` picks the implementations."""

from __future__ import annotations

from typing import Protocol

from zalo_order_assistant.events import Order, OrderNotApplied, OrderPublished, PublishFailed
from zalo_order_assistant.voice_commands.model import Command, Failed, Parsed


class CommandSource(Protocol):
    """The Voice Command API: claim and ack. Only the voice channel calls it (order-intake slice 2)."""

    def claim(self, traceparent: str) -> Command | None: ...
    def finish(self, command_id: str, status: str, result: dict, traceparent: str) -> bool: ...


class Parser(Protocol):
    def parse(self, command: Command, timeout: float | None = None) -> Parsed | Failed: ...


class LinePublisher(Protocol):
    def publish_now(
        self, order: Order, traceparent: str | None = None, *, timeout: float | None = None
    ) -> OrderPublished | OrderNotApplied | PublishFailed: ...

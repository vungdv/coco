"""One claimed command on its way through the `voice` intent. Data only."""

from __future__ import annotations

from dataclasses import dataclass

from zalo_order_assistant.contracts.voice_command import Command


@dataclass
class VoiceCase:
    command: Command
    deadline: float | None = None  # the Unix time by which it must be settled, set by the channel from the lease
    traceparent: str | None = None

"""The voice channel (ADR-0019 step 2): voice commands claimed in as `intake.voice.command.v1` CloudEvents, each
outcome acked to the Voice Command API, then closed. Spec: docs/specs/order-intake/2.design.md."""

from zalo_order_assistant.channels.voice.channel import RESULT_UNKNOWN, VoiceChannel, answer
from zalo_order_assistant.channels.voice.event import CHANNEL, COMMAND_V1, to_command, to_event

__all__ = ["CHANNEL", "COMMAND_V1", "RESULT_UNKNOWN", "VoiceChannel", "answer", "to_command", "to_event"]

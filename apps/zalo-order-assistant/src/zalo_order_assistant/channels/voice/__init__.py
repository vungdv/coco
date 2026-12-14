"""The voice channel (ADR-0019): voice commands claimed in as `intake.voice.command.v1` CloudEvents, each outcome
acked to the Voice Command API, then closed. Spec: docs/specs/order-intake/2.design.md."""

from zalo_order_assistant.channels.voice.channel import RESULT_UNKNOWN, VoiceChannel, answer
from zalo_order_assistant.channels.voice.client import ApiError, VoiceCommandClient
from zalo_order_assistant.channels.voice.command import Command, DayOrder
from zalo_order_assistant.channels.voice.event import CHANNEL, COMMAND_V1, to_command, to_event
from zalo_order_assistant.channels.voice.poller import VoicePoller

__all__ = [
    "CHANNEL",
    "COMMAND_V1",
    "RESULT_UNKNOWN",
    "ApiError",
    "Command",
    "DayOrder",
    "VoiceChannel",
    "VoiceCommandClient",
    "VoicePoller",
    "answer",
    "to_command",
    "to_event",
]

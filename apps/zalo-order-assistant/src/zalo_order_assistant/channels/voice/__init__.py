"""The voice channel (ADR-0019): voice commands claimed in as `intake.voice.command.v1` CloudEvents, each outcome
acked to the Voice Command API, then closed. Spec: docs/specs/order-intake/2.design.md."""

from zalo_order_assistant.channels.voice.channel import VoiceChannel
from zalo_order_assistant.channels.voice.client import ApiError, VoiceCommandClient
from zalo_order_assistant.channels.voice.poller import VoicePoller
from zalo_order_assistant.contracts.voice_command import CHANNEL

__all__ = ["CHANNEL", "ApiError", "VoiceChannel", "VoiceCommandClient", "VoicePoller"]

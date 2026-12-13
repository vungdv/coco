"""The Zalo channel (ADR-0019): Zalo messages in as `intake.zalo.message.v1` CloudEvents, outcomes recorded by
closing the event. Spec: docs/specs/order-intake/2.design.md."""

from zalo_order_assistant.channels.zalo.channel import ZaloChannel
from zalo_order_assistant.channels.zalo.event import CHANNEL, MESSAGE_V1, to_event, to_message
from zalo_order_assistant.channels.zalo.legacy import import_legacy_stores

__all__ = ["CHANNEL", "MESSAGE_V1", "ZaloChannel", "import_legacy_stores", "to_event", "to_message"]

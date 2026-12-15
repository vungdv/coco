"""The Zalo channel (ADR-0019): Zalo messages in as `intake.zalo.message.v1` CloudEvents, outcomes recorded by
closing the event. Spec: docs/specs/order-intake/2.design.md."""

from zalo_order_assistant.channels.zalo.channel import ZaloChannel
from zalo_order_assistant.channels.zalo.legacy import import_legacy_stores
from zalo_order_assistant.contracts.zalo_message import CHANNEL

__all__ = ["CHANNEL", "ZaloChannel", "import_legacy_stores"]

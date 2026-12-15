"""The Zalo adapter (ADR-0019): Zalo messages in as `intake.zalo.message.v1` CloudEvents, each enqueued once per
message key. Spec: docs/specs/order-intake/2.design.md."""

from assistant.channels.zalo.channel import ZaloChannel
from assistant.channels.zalo.legacy import import_legacy_stores
from assistant.contracts.zalo_message import CHANNEL

__all__ = ["CHANNEL", "ZaloChannel", "import_legacy_stores"]

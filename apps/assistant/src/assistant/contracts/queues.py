"""The names of the queues (ADR-0021 "Events and queues"). The queue knows none of them; the parts that use it agree on
them here."""

from __future__ import annotations

JOURNAL = "journal"
REPLIES_VOICE = "replies.voice"
READER_STATE = "reader.state"  # the Zalo reader's states, for the runner


def inbox(channel: str) -> str:
    """Where a channel's adapter enqueues its inputs and the Order Assistant dequeues them."""
    return f"inbox.{channel}"

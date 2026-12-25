"""The Message channel's numbers for monitoring: its state, when it last reported and last read, its reading window, the
messages sent and the messages not passed on. Names, units and labels are a contract:
docs/specs/monitoring/2.design.md, "Contracts: the numbers".

The reader only says what happened. Whether that is good or bad is decided in the monitoring rules, not here. A label's
value always comes from a fixed list in the code, never from a message, a chat or an error's text (monitoring 5.1).

`messaging.*` follows the OpenTelemetry messaging conventions v1.46.0, which are still in development.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from opentelemetry.metrics import Meter, NoOpMeter

from zalo_reader.events import IgnoredReason, ReaderStatus
from zalo_reader.ports import EventQueue, QueueUnavailable
from zalo_reader.wire import INBOX

WAITING_FOR_QUEUE = "WAITING_FOR_QUEUE"  # a publish is tried again; no chat is read meanwhile
STATES = (*(s.value for s in ReaderStatus), WAITING_FOR_QUEUE)
PUBLISH_ERRORS = (QueueUnavailable.__name__, ValueError.__name__)  # what `SupabaseQueuePublisher` raises


def _sent_labels(queue: str, error_type: str | None) -> dict[str, str]:
    labels = {
        "messaging.system.name": "supabase",
        "messaging.operation.name": "publish",
        "messaging.destination.name": queue,
    }
    return {**labels, "error.type": error_type} if error_type else labels


class ChannelNumbers:
    def __init__(self, meter: Meter, reading_window: timedelta, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._polled: ReaderStatus | None = None
        # The state has no unit: with the unit "1", the Collector would add `_ratio` to its name in Prometheus.
        self._state = meter.create_gauge(
            "bep.channel.state", description="1 for the Message channel's present state, 0 for the others"
        )
        self._last_report = meter.create_gauge(
            "bep.channel.last_report.time", unit="s", description="When a poll or a try to publish last ended"
        )
        self._last_read = meter.create_gauge(
            "bep.channel.last_read.time", unit="s", description="When a poll last could read the chats"
        )
        window = meter.create_gauge(
            "bep.channel.reading_window", unit="s", description="How far back a start reads; 0 means no limit"
        )
        self._sent = meter.create_counter(
            "messaging.client.sent.messages",
            unit="{message}",
            description="Tries to put a message on the queue; one with no error.type passed the message on",
        )
        self._ignored = meter.create_counter(
            "bep.channel.messages.ignored",
            unit="{message}",
            description="Messages seen and not passed on, by reason",
        )
        window.set(reading_window.total_seconds())
        # Start the counters at zero, or the first failure can go uncounted (monitoring 2.7).
        for error_type in (None, *PUBLISH_ERRORS):
            self._sent.add(0, _sent_labels(INBOX, error_type))
        for reason in IgnoredReason:
            self._ignored.add(0, {"reason": reason.value})

    def polled(self, state: ReaderStatus) -> None:
        """A poll ended and found `state`."""
        now = self._clock()
        self._polled = state
        self._last_report.set(now)
        if state is ReaderStatus.READY:
            self._last_read.set(now)
        self._show(state.value)

    def tried_to_publish(self, queue: str, error: Exception | None) -> None:
        """One try to publish ended. While the queue is out of reach the state says so, until a try works."""
        self._sent.add(1, _sent_labels(queue, type(error).__name__ if error else None))
        self._last_report.set(self._clock())
        if isinstance(error, QueueUnavailable):
            self._show(WAITING_FOR_QUEUE)
        elif self._polled is not None:
            self._show(self._polled.value)

    def ignored(self, reason: IgnoredReason) -> None:
        self._ignored.add(1, {"reason": reason.value})

    def _show(self, present: str) -> None:
        for state in STATES:
            self._state.set(int(state == present), {"state": state})


NO_NUMBERS = ChannelNumbers(NoOpMeter("zalo_reader"), timedelta(0))


class CountedQueue:
    """Counts each try to publish. It goes inside `RetryingQueue`, which hides the tries that failed."""

    def __init__(self, queue: EventQueue, numbers: ChannelNumbers) -> None:
        self._queue, self._numbers = queue, numbers

    def publish(self, queue: str, event: dict[str, Any]) -> None:
        try:
            self._queue.publish(queue, event)
        except Exception as exc:
            self._numbers.tried_to_publish(queue, exc)
            raise
        self._numbers.tried_to_publish(queue, None)

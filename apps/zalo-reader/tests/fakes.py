"""A queue that records what is published, standing in for the Event Queue API at the external boundary."""

from __future__ import annotations

from zalo_reader.queue import QueueUnavailable


class RecordingQueue:
    def __init__(self, fail_first: int = 0) -> None:
        self.published: list[tuple[str, dict]] = []
        self.fail_first = fail_first

    def publish(self, queue: str, event: dict) -> None:
        if self.fail_first > 0:
            self.fail_first -= 1
            raise QueueUnavailable("down")
        self.published.append((queue, event))

    def on(self, queue: str) -> list[dict]:
        return [e for q, e in self.published if q == queue]

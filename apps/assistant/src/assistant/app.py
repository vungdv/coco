"""The running app: run the Order Assistant until stopped, then stop in order. `app_factory.py` builds it."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from assistant.intake_queue import EventQueue
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.status import IntentStatus
from assistant.ports import LinePublisher

log = logging.getLogger("assistant")  # the name the log lines have always shown


@dataclass
class App:
    runner: Runner
    assistant: OrderAssistant
    statuses: Sequence[IntentStatus]
    publisher: LinePublisher
    queue: EventQueue

    def run(self) -> None:
        try:
            for status in self.statuses:
                status.emit()
            self.runner.run()
        finally:
            self.queue.shutdown()

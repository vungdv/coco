"""The running app: run the Order Assistant until stopped, then stop in order. `app_factory.py` builds it."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from assistant.intake_queue import DepthQueue
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.status import PipelineStatus
from assistant.ports import LinePublisher

log = logging.getLogger("assistant")  # the name the log lines have always shown


@dataclass
class App:
    runner: Runner
    assistant: OrderAssistant
    status: PipelineStatus
    publisher: LinePublisher
    queue: DepthQueue

    def run(self) -> None:
        try:
            self.status.emit()
            self.runner.run()
        finally:
            self.queue.shutdown()

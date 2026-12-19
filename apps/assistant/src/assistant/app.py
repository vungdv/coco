"""The running app: run the Order Assistant until stopped, then stop in order. `app_factory.py` builds it."""

from __future__ import annotations

from dataclasses import dataclass

from assistant.health import Health
from assistant.intake_queue import EventQueue
from assistant.order_assistant import OrderAssistant, Runner
from assistant.ports import LinePublisher


@dataclass
class App:
    runner: Runner
    assistant: OrderAssistant
    publisher: LinePublisher
    queue: EventQueue
    health: Health

    def run(self) -> None:
        try:
            self.runner.run()
        finally:
            self.queue.shutdown()

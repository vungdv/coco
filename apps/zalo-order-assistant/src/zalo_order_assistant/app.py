"""The running app: recover the queue, start the inputs, run the Order Assistant until stopped, then stop in order.
`app_factory.py` builds it."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from zalo_order_assistant.channels.voice import VoicePoller
from zalo_order_assistant.channels.zalo import ZaloChannel
from zalo_order_assistant.intake_queue import EventQueue
from zalo_order_assistant.order_assistant import OrderAssistant, Runner
from zalo_order_assistant.order_assistant.status import PipelineStatus
from zalo_order_assistant.ports import LinePublisher, MessageSource

log = logging.getLogger("zalo_order_assistant")  # the name the log lines have always shown


@dataclass
class App:
    runner: Runner
    assistant: OrderAssistant
    status: PipelineStatus
    reader: MessageSource
    publisher: LinePublisher
    queue: EventQueue
    channel: ZaloChannel
    voice: VoicePoller

    def run(self) -> None:
        try:
            if requeued := self.queue.recover():  # before anything is taken: finish what an unclean exit cut off
                log.warning("queue_recovered requeued=%d", requeued)
            self.status.emit()
            try:
                self.voice.start()
                self.reader.start()
                self.runner.run()
            finally:
                self.reader.stop()
                self.voice.stop()  # after the runner: an answer that is due still goes out
        finally:
            self.queue.shutdown()

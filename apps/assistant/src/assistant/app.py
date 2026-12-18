"""The running app: recover the queue, start the inputs, run the Order Assistant until stopped, then stop in order.
`app_factory.py` builds it."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from assistant.channels.voice import VoicePoller
from assistant.channels.zalo import ZaloChannel
from assistant.intake_queue import SqliteEventQueue, SupabaseEventQueue
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.status import PipelineStatus
from assistant.ports import LinePublisher, MessageSource

log = logging.getLogger("assistant")  # the name the log lines have always shown


@dataclass
class App:
    runner: Runner
    assistant: OrderAssistant
    status: PipelineStatus
    reader: MessageSource
    publisher: LinePublisher
    queue: SqliteEventQueue | SupabaseEventQueue
    channel: ZaloChannel
    voice: VoicePoller

    def run(self) -> None:
        try:
            if self.queue.recovered:  # the queue put them back at open: finish what an unclean exit cut off
                log.warning("queue_recovered requeued=%d", self.queue.recovered)
            self.runner.drop_stale_states()  # before the reader starts, so it drops none of this run's
            self.status.emit()
            try:
                self.voice.start()
                self.reader.start()
                self.runner.run()
            finally:
                self.channel.stop()  # a publish waiting for the queue ends, so the reader can stop
                self.reader.stop()
                self.voice.stop()  # after the runner: an answer that is due still goes out
        finally:
            self.queue.shutdown()

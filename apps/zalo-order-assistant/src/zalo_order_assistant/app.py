"""The running app: recover the queue, start the inputs, run the Order Assistant until stopped, then stop in order.
`main.py` builds it."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from zalo_order_assistant.channels.voice import CHANNEL as VOICE_CHANNEL
from zalo_order_assistant.channels.voice import VoicePoller
from zalo_order_assistant.channels.zalo import ZaloChannel
from zalo_order_assistant.contracts.queues import REPLIES_VOICE, inbox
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
    voice: VoicePoller | None = None

    def run(self) -> None:
        try:
            if requeued := self.queue.recover():  # before anything is taken: finish what an unclean exit cut off
                log.warning("queue_recovered requeued=%d", requeued)
            if not self.voice:
                warn_voice_held(self.queue)
            self.status.emit()
            try:
                if self.voice:
                    self.voice.start()
                self.reader.start()
                self.runner.run()
            finally:
                self.reader.stop()
                if self.voice:
                    self.voice.stop()  # after the runner: an answer that is due still goes out
        finally:
            self.queue.shutdown()


def warn_voice_held(queue: EventQueue) -> None:
    """Voice is off but the file still holds voice commands from a run that had it on (order-intake 3.10): they wait,
    untouched, for a start with voice on, and Zalo is not held behind them. Counts only, never text or a name."""
    open_, unanswered = queue.depth(inbox(VOICE_CHANNEL)), queue.depth(REPLIES_VOICE)
    if open_ or unanswered:
        log.warning("voice_events_held voice=OFF open=%d unacked=%d", open_, unanswered)

"""The composition root: the only place that picks the concrete colleagues and wires them into an `App`
(order-intake 2.design.md). `main.py` calls `build`; `app.py` runs what it returns."""

from __future__ import annotations

from collections.abc import Callable

from zalo_order_assistant.app import App
from zalo_order_assistant.channels.voice import VoiceChannel, VoiceCommandClient, VoicePoller
from zalo_order_assistant.channels.zalo import CHANNEL as ZALO_CHANNEL
from zalo_order_assistant.channels.zalo import ZaloChannel, import_legacy_stores
from zalo_order_assistant.config import Config
from zalo_order_assistant.contracts.queues import inbox
from zalo_order_assistant.intake_queue import open_queue
from zalo_order_assistant.journal import Journal, SqliteJournalStore
from zalo_order_assistant.order_assistant import OrderAssistant, Runner
from zalo_order_assistant.order_assistant.status import LaneStatus, PipelineStatus
from zalo_order_assistant.order_assistant.voice import VoiceIntent
from zalo_order_assistant.order_assistant.zalo import ZaloIntent
from zalo_order_assistant.order_publisher import SupabaseOrderPublisher
from zalo_order_assistant.ports import Mediator, MessageSource
from zalo_order_assistant.shared.model_adapter import create_model_runtime
from zalo_order_assistant.shared.retry import RetryPolicy
from zalo_order_assistant.zalo_reader import create_reader


def build(
    config: Config,
    *,
    on_status: Callable[[str], None] | None = None,
    reader_factory: Callable[[Mediator], MessageSource] | None = None,
) -> App:
    """Create the event queue, the journal, the two channels, the intents and the Order Assistant, and wire them.
    `reader_factory` replaces the Zalo Reader (for example with a Reader that replays recorded messages); it gets the
    Zalo channel as its mediator."""
    queue = open_queue(config.pipeline.queue_db_path, retention_days=config.pipeline.queue_retention_days)
    store = SqliteJournalStore(config.pipeline.queue_db_path)  # the queue has migrated the file by now
    import_legacy_stores(queue, store, config.reader.state_db_path, config.pipeline.audit_db_path)
    retry = RetryPolicy(max_seconds=config.pipeline.retry_max_backoff_seconds)  # every outbound call's
    publisher = SupabaseOrderPublisher(config.publisher)

    status = PipelineStatus(lambda: queue.depth(inbox(ZALO_CHANNEL)), on_status)
    zalo = ZaloIntent(
        create_model_runtime(config.zalo.model_settings),
        status,
        include_own_messages=config.pipeline.include_own_messages,
        max_days_ahead=config.zalo.max_days_ahead,
    )
    voice = VoiceIntent(create_model_runtime(config.voice.model_settings), LaneStatus("voice", on_status))
    voice_channel = VoiceChannel(
        queue,
        VoiceCommandClient(config.publisher.supabase_url, config.publisher.api_key, config.publisher.timeout_seconds),
    )

    # Voice first: a chef is waiting at the board and the command's lease is running (ADR-0019 rule 4).
    assistant = OrderAssistant(
        queue,
        [voice, zalo],
        publisher,
        Journal(queue, store),
        max_attempts=config.pipeline.max_attempts,
        retry=retry,
    )
    runner = Runner(assistant, statuses=[status, voice.status], on_reader=status.reader)
    channel = ZaloChannel(queue, runner)
    reader = reader_factory(channel) if reader_factory else create_reader(channel, config.reader)
    poller = VoicePoller(voice_channel, set_state=voice.status.set, retry=retry, poll_seconds=config.voice.poll_seconds)
    return App(runner, assistant, status, reader, publisher, queue, channel, poller)

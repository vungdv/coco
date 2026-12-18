"""The composition root: the only place that picks the concrete colleagues and wires them into an `App`
(order-intake 2.design.md). `main.py` calls `build`; `app.py` runs what it returns."""

from __future__ import annotations

from collections.abc import Callable

from assistant.app import App
from assistant.channels.voice import VoiceChannel, VoiceCommandClient, VoicePoller
from assistant.channels.zalo import CHANNEL as ZALO_CHANNEL
from assistant.channels.zalo import ZaloChannel, import_legacy_stores
from assistant.config import Config
from assistant.contracts.queues import inbox
from assistant.intake_queue import SqliteEventQueue, SupabaseEventQueue, open_queue
from assistant.journal import Journal, SqliteJournalStore
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.preorder import PreorderIntent
from assistant.order_assistant.status import LaneStatus, PipelineStatus
from assistant.order_assistant.voice import VoiceIntent
from assistant.order_publisher import SupabaseOrderPublisher
from assistant.ports import Mediator, MessageSource
from assistant.shared.model_adapter import create_model_runtime
from assistant.shared.retry import RetryPolicy
from assistant.zalo_reader import create_reader


def _open_queue(config: Config) -> SqliteEventQueue | SupabaseEventQueue:
    """The queue the config names (ADR-0026). The SQLite file also holds the journal, so it is opened, and migrated, in
    either case; until the journal has its own file, a Supabase queue still needs it."""
    pipeline = config.pipeline
    sqlite = open_queue(pipeline.queue_db_path)
    if pipeline.queue_backend != "supabase":
        return sqlite
    sqlite.shutdown()
    p = config.publisher
    return SupabaseEventQueue(p.supabase_url, p.api_key, timeout=p.timeout_seconds)


def build(
    config: Config,
    *,
    on_status: Callable[[str], None] | None = None,
    reader_factory: Callable[[Mediator], MessageSource] | None = None,
) -> App:
    """Create the event queue, the journal, the two channels, the intents and the Order Assistant, and wire them.
    `reader_factory` replaces the Zalo Reader (for example with a Reader that replays recorded messages); it gets the
    Zalo channel as its mediator."""
    queue = _open_queue(config)
    store = SqliteJournalStore(config.pipeline.queue_db_path)  # the queue has migrated the file by now
    import_legacy_stores(store, config.reader.state_db_path, config.pipeline.audit_db_path)
    retry = RetryPolicy(max_seconds=config.pipeline.retry_max_backoff_seconds)  # every outbound call's
    publisher = SupabaseOrderPublisher(config.publisher)

    status = PipelineStatus(lambda: queue.depth(inbox(ZALO_CHANNEL)), on_status)
    zalo = PreorderIntent(
        create_model_runtime(config.zalo.model_settings),
        status,
        include_own_messages=config.pipeline.include_own_messages,
        max_days_ahead=config.zalo.max_days_ahead,
    )
    voice = VoiceIntent(create_model_runtime(config.voice.model_settings), LaneStatus("voice", on_status))
    voice_channel = VoiceChannel(
        queue,
        VoiceCommandClient(config.publisher.supabase_url, config.publisher.api_key, config.publisher.timeout_seconds),
        depth=queue.depth,
    )

    # Voice first: a chef is waiting at the board and the command's lease is running (ADR-0019 rule 4).
    assistant = OrderAssistant(
        [voice, zalo],
        publisher,
        Journal(queue, store),
        max_attempts=config.pipeline.max_attempts,
        retry=retry,
    )
    runner = Runner(queue, assistant, statuses=[status, voice.status], on_reader=status.reader)
    channel = ZaloChannel(queue)
    reader = reader_factory(channel) if reader_factory else create_reader(channel, config.reader)
    poller = VoicePoller(voice_channel, set_state=voice.status.set, retry=retry, poll_seconds=config.voice.poll_seconds)
    return App(runner, assistant, status, reader, publisher, queue, channel, poller)

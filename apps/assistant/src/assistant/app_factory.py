"""The composition root: the only place that picks the concrete colleagues and wires them into an `App`
(order-intake 2.design.md). `main.py` calls `build`; `app.py` runs what it returns."""

from __future__ import annotations

from collections.abc import Callable

from assistant.app import App
from assistant.config import Config
from assistant.contracts.queues import inbox
from assistant.contracts.zalo_message import CHANNEL as ZALO_CHANNEL
from assistant.intake_queue import DepthQueue, SupabaseEventQueue
from assistant.journal import Journal, SqliteJournalStore
from assistant.journal.legacy import import_legacy_stores
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.preorder import PreorderIntent
from assistant.order_assistant.status import LaneStatus, PipelineStatus
from assistant.order_assistant.voice import VoiceIntent
from assistant.order_publisher import SupabaseOrderPublisher
from assistant.shared.model_adapter import create_model_runtime
from assistant.shared.retry import RetryPolicy


def build(
    config: Config,
    *,
    on_status: Callable[[str], None] | None = None,
    queue: DepthQueue | None = None,
) -> App:
    """Create the event queue, the journal, the intents and the Order Assistant, and wire them. The Zalo reader is
    another app (`apps/zalo-reader`): it reaches the Assistant only through the queue (ADR-0027)."""
    p = config.publisher
    if queue is None:  # the restaurant of the key; a test brings its own
        queue = SupabaseEventQueue(p.supabase_url, p.api_key, timeout=p.timeout_seconds)
    store = SqliteJournalStore(config.pipeline.journal_db_path)
    import_legacy_stores(store, config.pipeline.state_db_path, config.pipeline.audit_db_path)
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
    # Voice first: a chef is waiting at the board and the command's deadline is running (ADR-0019 rule 4).
    assistant = OrderAssistant(
        [voice, zalo],
        publisher,
        Journal(queue, store),
        max_attempts=config.pipeline.max_attempts,
        retry=retry,
    )
    runner = Runner(queue, assistant, statuses=[status, voice.status], on_reader=status.reader)
    return App(runner, assistant, status, publisher, queue)

"""Entry point: the only place that picks the concrete colleagues and wires them together (order-intake 2.design.md).

    uv run zalo-order-assistant

Configuration comes from the environment and `.env` (spec §2.7), read by `config.py`. `logs.py` sets up logging and
`app.py` runs what `build` wires. Ctrl+C (SIGINT) or SIGTERM stops cleanly: the message in flight goes back to the
intake queue with no attempt counted, and is handled again on the next start.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import TextIO

from dotenv import find_dotenv, load_dotenv

from zalo_order_assistant.app import App
from zalo_order_assistant.channels.voice import VoiceChannel, VoiceCommandClient, VoicePoller
from zalo_order_assistant.channels.zalo import CHANNEL as ZALO_CHANNEL
from zalo_order_assistant.channels.zalo import ZaloChannel, import_legacy_stores
from zalo_order_assistant.config import Config
from zalo_order_assistant.contracts.queues import inbox
from zalo_order_assistant.intake_queue import EventQueue, open_queue
from zalo_order_assistant.journal import Journal, SqliteJournalStore
from zalo_order_assistant.logs import setup_logging
from zalo_order_assistant.order_assistant import OrderAssistant, Runner
from zalo_order_assistant.order_assistant.intent import AnyIntent, Status
from zalo_order_assistant.order_assistant.status import LaneStatus, PipelineStatus
from zalo_order_assistant.order_assistant.voice import VoiceIntent
from zalo_order_assistant.order_assistant.zalo import ZaloIntent
from zalo_order_assistant.order_publisher import SupabaseOrderPublisher
from zalo_order_assistant.ports import Mediator, MessageSource
from zalo_order_assistant.shared.model_adapter import create_model_runtime
from zalo_order_assistant.shared.retry import RetryPolicy
from zalo_order_assistant.zalo_reader import create_reader

log = logging.getLogger("zalo_order_assistant")


def status_printer(stream: TextIO | None = None):
    def show(line: str) -> None:
        print(f"[status] {line}", file=stream or sys.stdout, flush=True)

    return show


@dataclass(frozen=True)
class VoiceWiring:
    """The voice parts `build` wires in. With voice on: the voice intent and the voice channel. With voice off: none,
    so the Order Assistant does not list `inbox.voice` and the voice events left in the file wait, so Zalo goes on
    (order-intake 3.10)."""

    intent: VoiceIntent | None = None
    channel: VoiceChannel | None = None

    @classmethod
    def on(cls, config: Config, queue: EventQueue, on_status: Callable[[str], None] | None) -> VoiceWiring:
        intent = VoiceIntent(create_model_runtime(config.voice.model_settings), LaneStatus("voice", on_status))
        client = VoiceCommandClient(
            config.publisher.supabase_url, config.publisher.api_key, config.publisher.timeout_seconds
        )
        return cls(intent, VoiceChannel(queue, client))

    @classmethod
    def off(cls) -> VoiceWiring:
        return cls()

    @property
    def intents(self) -> list[AnyIntent]:
        return [self.intent] if self.intent else []

    @property
    def statuses(self) -> list[Status]:
        return [self.intent.status] if self.intent else []

    def poller(self, retry: RetryPolicy, poll_seconds: float) -> VoicePoller | None:
        """The thread that claims commands and sends the answers back; None when voice is off."""
        if self.intent is None or self.channel is None:
            return None
        return VoicePoller(self.channel, set_state=self.intent.status.set, retry=retry, poll_seconds=poll_seconds)


def build(
    config: Config,
    *,
    on_status: Callable[[str], None] | None = None,
    reader_factory: Callable[[Mediator], MessageSource] | None = None,
) -> App:
    """Create the event queue, the journal, the two adapters, the intents and the Order Assistant, and wire them.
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
    voice = VoiceWiring.on(config, queue, on_status) if config.voice.enabled else VoiceWiring.off()

    # Voice first: a chef is waiting at the board and the command's lease is running (ADR-0019 rule 4).
    assistant = OrderAssistant(
        queue,
        [*voice.intents, zalo],
        publisher,
        Journal(queue, store),
        max_attempts=config.pipeline.max_attempts,
        retry=retry,
    )
    runner = Runner(assistant, statuses=[status, *voice.statuses], on_reader=status.reader)
    channel = ZaloChannel(queue, runner)
    reader = reader_factory(channel) if reader_factory else create_reader(channel, config.reader)
    poller = voice.poller(retry, config.voice.poll_seconds)
    return App(runner, assistant, status, reader, publisher, queue, channel, poller)


def log_startup(config: Config) -> None:
    log.info(
        "starting chat=%s provider=%s model=%s backfill_days=%g retention_days=%g max_attempts=%d include_own=%s"
        " voice=%s",
        "configured" if config.reader.zalo_chat else "the open group",
        config.zalo.provider,
        config.zalo.model,
        config.reader.backfill_days,
        config.pipeline.queue_retention_days,
        config.pipeline.max_attempts,
        config.pipeline.include_own_messages,
        "on" if config.voice.enabled else "OFF",
    )
    if config.voice.enabled:  # 9.8: provider and model only
        log.info("voice provider=%s model=%s", config.voice.provider, config.voice.model)


def main() -> None:
    load_dotenv(find_dotenv(usecwd=True))  # .env of the working directory, like the ./data paths
    try:
        config = Config.from_env()
    except ValueError as exc:
        print(f"configuration error: {exc} (see .env.example)", file=sys.stderr)
        raise SystemExit(2) from exc
    setup_logging(config.secrets, os.environ.get("LOG_LEVEL", "INFO"))
    log_startup(config)
    try:
        app = build(config, on_status=status_printer())
    except ValueError as exc:  # a setting only the model runtime can check, such as OLLAMA_URL
        print(f"configuration error: {exc} (see .env.example)", file=sys.stderr)
        raise SystemExit(2) from exc

    def stop(signum: int, _frame: object) -> None:
        log.info("stopping (signal %d)", signum)
        app.runner.stop()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    app.run()
    log.info("stopped")


if __name__ == "__main__":
    main()

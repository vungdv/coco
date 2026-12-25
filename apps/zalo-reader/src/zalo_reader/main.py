"""Entry point of the Zalo reader: reads the configuration, sets up logging and signals, and runs the reader until it
is stopped (Ctrl+C or SIGTERM) or gives up because the browser cannot be restarted (preorder 8.5).

    uv run zalo-reader
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading

from dotenv import find_dotenv, load_dotenv

from zalo_reader import create_reader
from zalo_reader.channel_numbers import ChannelNumbers, CountedQueue
from zalo_reader.config import Config
from zalo_reader.logs import setup_logging
from zalo_reader.qr_store import SupabaseLoginQrStore
from zalo_reader.queue import SupabaseQueuePublisher
from zalo_reader.retry import RetryingQueue, RetryPolicy
from zalo_reader.telemetry import Telemetry, telemetry

log = logging.getLogger("zalo_reader")


def main() -> None:
    load_dotenv(find_dotenv(usecwd=True))  # .env of the working directory, like the ./data paths
    try:
        config = Config.from_env()
    except ValueError as exc:
        print(f"configuration error: {exc} (see .env.example)", file=sys.stderr)
        raise SystemExit(2) from exc
    setup_logging(config.secrets, os.environ.get("LOG_LEVEL", "INFO"))
    with telemetry(config.secrets) as tel:  # the block ends after the last event, so what is left is sent
        run(config, tel)


def run(config: Config, tel: Telemetry) -> None:
    log.info("starting backfill_time=%s", config.reader.backfill_time)
    http_queue = SupabaseQueuePublisher(config.supabase_url, config.api_key, timeout=config.publish_timeout_seconds)
    numbers = ChannelNumbers(tel.meter, config.reader.backfill_time)
    policy = RetryPolicy(max_seconds=config.retry_max_backoff_seconds)
    queue = RetryingQueue(CountedQueue(http_queue, numbers), policy)
    qr_store = SupabaseLoginQrStore(config.supabase_url, config.api_key, timeout=config.login_qr_timeout_seconds)
    reader = create_reader(queue, config.reader, qr_store, tel, numbers)
    stop = threading.Event()

    def on_signal(signum: int, _frame: object) -> None:
        log.info("stopping (signal %d)", signum)
        stop.set()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    reader.start()
    while not stop.is_set() and not reader.finished.wait(0.5):
        pass
    queue.stop()  # a publish waiting for the queue ends, so the reader can stop
    reader.stop()
    http_queue.close()
    qr_store.close()
    gave_up = reader.finished.is_set() and not stop.is_set()
    log.info("stopped gave_up=%s", gave_up)
    if gave_up:
        raise SystemExit(1)  # the browser failed: the state is already published


if __name__ == "__main__":
    main()

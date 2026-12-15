"""Entry point: reads the configuration, sets up logging and signals, and runs the `App` that `app_factory.build` wires.

    uv run zalo-order-assistant

Configuration comes from the environment and `.env` (spec §2.7), read by `config.py`. `logs.py` sets up logging and
`app.py` runs what `app_factory.build` wires. Ctrl+C (SIGINT) or SIGTERM stops cleanly: the message in flight goes
back to the intake queue with no attempt counted, and is handled again on the next start.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
from typing import TextIO

from dotenv import find_dotenv, load_dotenv

from zalo_order_assistant.app_factory import build
from zalo_order_assistant.config import Config
from zalo_order_assistant.logs import setup_logging

__all__ = ["build", "log_startup", "main", "status_printer"]

log = logging.getLogger("zalo_order_assistant")


def status_printer(stream: TextIO | None = None):
    def show(line: str) -> None:
        print(f"[status] {line}", file=stream or sys.stdout, flush=True)

    return show


def log_startup(config: Config) -> None:
    log.info(
        "starting chat=%s provider=%s model=%s backfill_days=%g retention_days=%g max_attempts=%d include_own=%s",
        "configured" if config.reader.zalo_chat else "the open group",
        config.zalo.provider,
        config.zalo.model,
        config.reader.backfill_days,
        config.pipeline.queue_retention_days,
        config.pipeline.max_attempts,
        config.pipeline.include_own_messages,
    )
    log.info("voice provider=%s model=%s", config.voice.provider, config.voice.model)  # 9.8: provider and model only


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

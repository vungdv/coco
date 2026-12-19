"""Entry point: reads the configuration, sets up logging and signals, and runs the `App` that `app_factory.build` wires.

    uv run assistant

Configuration comes from the environment and `.env` (spec §2.7), read by `config.py`. `logs.py` sets up logging and
`app.py` runs what `app_factory.build` wires. Ctrl+C (SIGINT) or SIGTERM stops cleanly: the try in progress finishes
first, and a message that waits for its retry goes back to the intake queue with no attempt counted. A second one ends
the process at once; its message is ready again when its lease ends.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
from collections.abc import Callable
from typing import TextIO

from dotenv import find_dotenv, load_dotenv

from assistant.app_factory import build
from assistant.config import Config
from assistant.logs import setup_logging

__all__ = ["build", "log_startup", "main", "status_printer", "stop_on_signal"]

log = logging.getLogger("assistant")


def status_printer(stream: TextIO | None = None):
    def show(line: str) -> None:
        print(f"[status] {line}", file=stream or sys.stdout, flush=True)

    return show


def log_startup(config: Config) -> None:
    log.info(
        "starting provider=%s model=%s max_attempts=%d include_own=%s",
        config.zalo.provider,
        config.zalo.model,
        config.pipeline.max_attempts,
        config.pipeline.include_own_messages,
    )
    log.info("voice provider=%s model=%s", config.voice.provider, config.voice.model)  # 9.8: provider and model only


def stop_on_signal(stop: Callable[[], None]) -> None:
    """The first Ctrl+C or SIGTERM asks for a clean stop. The next one ends the process: a try may take a while."""

    def on_signal(signum: int, _frame: object) -> None:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        log.info("stopping (signal %d) after the try in progress; again to stop now", signum)
        stop()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)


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

    stop_on_signal(app.runner.stop)
    app.run()
    log.info("stopped")


if __name__ == "__main__":
    main()

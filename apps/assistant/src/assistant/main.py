"""Entry point: reads the configuration, sets up logging and signals, and runs the `App` that `app_factory.build` wires.

    uv run assistant

Configuration comes from the environment and `.env` (spec §2.7), read by `config.py`. `logs.py` sets up logging,
`app_factory.build` logs what it wired, `dependencies.py` logs whether the other systems answer, `health.py`
serves `/livez` and `/readyz`, and `app.py` runs it.
Ctrl+C (SIGINT) or SIGTERM stops cleanly: the try in progress finishes first, and a message that waits for its retry
goes back to the intake queue with no attempt counted. A second one ends the process at once; its message is ready
again when its lease ends.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
from collections.abc import Callable

from dotenv import find_dotenv, load_dotenv

from assistant.app_factory import build
from assistant.config import Config
from assistant.dependencies import log_dependencies
from assistant.health import HealthServer
from assistant.logs import setup_logging

__all__ = ["build", "main", "stop_on_signal"]

log = logging.getLogger("assistant")


def stop_on_signal(stop: Callable[[], None]) -> None:
    """The first Ctrl+C or SIGTERM asks for a clean stop. The next one ends the process: a try may take a while."""

    def on_signal(signum: int, _frame: object) -> None:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        stop()  # before the log line, which fails when the signal interrupted the writing of another one
        log.info("stopping (signal %d) after the try in progress; again to stop now", signum)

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
    try:
        app = build(config)
    except ValueError as exc:  # a setting only the model runtime can check, such as OLLAMA_URL
        print(f"configuration error: {exc} (see .env.example)", file=sys.stderr)
        raise SystemExit(2) from exc

    try:
        server = HealthServer(app.health, config.health_port)
    except OSError as exc:
        print(
            f"configuration error: HEALTH_PORT {config.health_port}: {exc.strerror}; is another Assistant running?",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc

    stop_on_signal(app.runner.stop)
    with server:
        log_dependencies(config)
        app.run()
    log.info("stopped")


if __name__ == "__main__":
    main()

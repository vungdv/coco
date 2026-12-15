"""Log setup and secret redaction. Imports nothing from the app, so any part may log before the rest is built."""

from __future__ import annotations

import logging
import sys
from typing import TextIO

REDACTED = "***"


class RedactSecrets(logging.Filter):
    """Last line of defence for NFR-3: no secret value ever reaches a log line, whatever logged it."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        self.secrets = [s for s in secrets if len(s) >= 4]

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secrets:
            return True
        msg = record.getMessage()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        for s in self.secrets:
            msg = msg.replace(s, REDACTED)
            if record.exc_text:
                record.exc_text = record.exc_text.replace(s, REDACTED)
        record.msg, record.args = msg, None
        return True


def setup_logging(secrets: list[str], level: str = "INFO", stream: TextIO | None = None) -> logging.Handler:
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(RedactSecrets(secrets))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    # the model runtime's HTTP client logs each request URL at INFO; the hosted one holds the account id
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    return handler

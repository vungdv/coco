"""The log lines about the Assistant itself, not about an event: what the start wired and what answers. They go where
the others go (assistant.telemetry.log), and never hold a key, or an address with what it may carry (Q-SEC-4)."""

import logging
from typing import Any
from urllib.parse import urlsplit

from assistant.dependencies import Results

_logger = logging.getLogger("assistant")


def wired(supabase_url: str, limits: dict[str, float]) -> None:
    """The order service, by its host only, and the limits the Assistant works with."""
    host = urlsplit(supabase_url).netloc.rpartition("@")[2]
    _info("wired", supabase=host, limits=limits)


def intent_wired(intent: str, version: int, provider: str, model: str) -> None:
    """One kind of input. Of its model only the provider and the name (preorder 9.11, voice-commands 9.8)."""
    _info("intent_wired", intent=intent, intent_version=version, provider=provider, model=model)


def dependencies_checked(results: Results) -> None:
    """One line for each system: an error for one that does not answer (preorder 8.7)."""
    for name, problem in results.items():
        if problem is None:
            _info("dependency_checked", dependency=name, available=True)
        else:
            fields = {"dependency": name, "available": False, "reason": problem}
            _logger.error("dependency_checked", extra={"assistant": fields})


def _info(event: str, **fields: Any) -> None:
    _logger.info(event, extra={"assistant": fields})

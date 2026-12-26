"""The log lines about the Assistant itself, not about an event: what the start wired, what answers, and the state of
each kind of input. They go where the others go (assistant.telemetry.log), and never hold a key, or an address with what
it may carry (Q-SEC-4)."""

import logging
from typing import Any
from urllib.parse import urlsplit

from assistant.dependencies import Results
from assistant.failures import label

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


_FIX = {
    "API_KEY_REFUSED": "Supabase refuses the API key: correct SUPABASE_API_KEY and restart",
    "ORDER_SERVICE_UNAVAILABLE": "Supabase does not answer: check the internet connection and the Supabase status page",
    "MODEL_UNAVAILABLE": "the model cannot be asked: start Ollama, and pull the model when it is not found",
}


def pipeline_state(intent: str, state: str, before: str, error: Exception | None) -> None:
    """The state of one kind of input changed. One that is not OK is an error, with how to fix it (preorder 8.4)."""
    if error is None:
        _info("pipeline_state", intent=intent, state=state, before=before)
    else:
        fields = {"intent": intent, "state": state, "before": before, "reason": label(error), "fix": _FIX[state]}
        _logger.error("pipeline_state", extra={"assistant": fields})


def health_listening(url: str) -> None:
    """Where `/livez` and `/readyz` are asked."""
    _info("health_listening", url=url)


def health_request_failed(error: Exception) -> None:
    _logger.error("health_request_failed", extra={"assistant": {"error": type(error).__name__}})


def _info(event: str, **fields: Any) -> None:
    _logger.info(event, extra={"assistant": fields})

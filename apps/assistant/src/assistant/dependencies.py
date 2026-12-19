"""What the Assistant needs from other systems, checked at the start (ADR-0032) and when `/readyz` asks (ADR-0033).

Each check is one short read that changes nothing. It logs what does not answer and never stops the start: the runner
waits an outage out (ADR-0031). The work itself also shows a failure (`order_assistant/status.py`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from assistant.config import Config
from assistant.contracts.queues import inbox
from assistant.intake_queue import QueueUnavailable, SupabaseEventQueue
from assistant.order_publisher import PublisherConfig, check_order_api
from assistant.shared.model_adapter import check_model

log = logging.getLogger("assistant")

CHECK_TIMEOUT_SECONDS = 5.0  # per check: long enough for a cold Edge Function, short enough to wait for at a start


def check_dependencies(config: Config, timeout: float = CHECK_TIMEOUT_SECONDS) -> dict[str, str | None]:
    """Each dependency by name, with what is wrong with it, or None when it answers. They are asked at the same time,
    so that all of them hanging takes no longer than one."""
    checks: dict[str, Callable[[], str | None]] = {
        "event_queue": partial(_check_event_queue, config.publisher, timeout),
        "order_api": partial(check_order_api, config.publisher, timeout),
    }
    for settings in (config.voice.model_settings, config.zalo.model_settings):
        # both intents often use the same model: the same name, so it is asked once
        checks[f"model:{settings.provider}/{settings.model}"] = partial(check_model, settings, timeout)
    with ThreadPoolExecutor(len(checks)) as pool:
        return dict(zip(checks, pool.map(lambda check: check(), checks.values()), strict=True))


def log_dependencies(config: Config) -> None:
    for name, problem in check_dependencies(config).items():
        if problem is None:
            log.info("dependency name=%s status=ok", name)
        else:
            log.error("dependency name=%s status=failed error=%s", name, problem)


def _check_event_queue(config: PublisherConfig, timeout: float) -> str | None:
    """Also proves the API key, which the Order API shares, and that the database answers."""
    queue = SupabaseEventQueue(config.supabase_url, config.api_key, timeout=timeout)
    try:
        queue.depth(inbox("zalo"))
    except QueueUnavailable as e:
        return str(e)
    except (ValueError, KeyError, TypeError):  # something else answers at this address, such as a Wi-Fi login page
        return "not an Event Queue API answer"
    finally:
        queue.shutdown()
    return None

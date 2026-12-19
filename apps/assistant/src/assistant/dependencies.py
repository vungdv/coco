"""What the Assistant needs from other systems, checked at the start (ADR-0032) and when `/readyz` asks (ADR-0033).

Each check is one short read that changes nothing. Whatever goes wrong in one is that check's failure: it is logged, it
hides no other check, and it never stops the start, as the runner waits an outage out (ADR-0031). The work itself also
shows a failure (`order_assistant/status.py`).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from functools import partial

from assistant.config import Config
from assistant.contracts.queues import inbox
from assistant.intake_queue import QueueUnavailable, SupabaseEventQueue
from assistant.order_publisher import PublisherConfig, check_order_api
from assistant.shared.model_adapter import check_model

log = logging.getLogger("assistant")

CHECK_TIMEOUT_SECONDS = 5.0  # to connect, and for the answer: long enough for a cold Edge Function
ROUND_SECONDS = 10.0  # for all checks together: `/readyz` answers within a monitor's timeout (README: 15 s)


def check_dependencies(config: Config, timeout: float = CHECK_TIMEOUT_SECONDS) -> dict[str, str | None]:
    """Each dependency by name, with what is wrong with it, or None when it answers. They are asked at the same time,
    and a check with no result after `ROUND_SECONDS` has failed. Its own timeout does not ensure that: it counts for
    each address of a host, and not for the name lookup."""
    checks: dict[str, Callable[[], str | None]] = {
        "event_queue": partial(_check_event_queue, config.publisher, timeout),
        "order_api": partial(check_order_api, config.publisher, timeout),
    }
    for settings in (config.voice.model_settings, config.zalo.model_settings):
        # both intents often use the same model: the same name, so it is asked once
        checks[f"model:{settings.provider}/{settings.model}"] = partial(check_model, settings, timeout)
    found: dict[str, str | None] = dict.fromkeys(checks, f"no result within {ROUND_SECONDS:g}s")

    def run(name: str, check: Callable[[], str | None]) -> None:
        try:
            found[name] = check()
        except Exception as e:  # the class only: the message may hold a key, such as one that no header can carry
            found[name] = type(e).__name__

    # daemon threads and no pool: a pool waits for a check that hangs, at the latest when the process ends
    threads = [threading.Thread(target=run, args=check, daemon=True) for check in checks.items()]
    for t in threads:
        t.start()
    end = time.monotonic() + ROUND_SECONDS
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    return dict(found)  # a copy: a check that ends late changes nothing any more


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
    except UnicodeEncodeError:  # also a ValueError, but nothing was sent: no header can carry this key
        raise
    except (ValueError, KeyError, TypeError):  # something else answers at this address, such as a Wi-Fi login page
        return "not an Event Queue API answer"
    finally:
        queue.shutdown()
    return None

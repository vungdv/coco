"""The composition root: the only place that picks the concrete colleagues and wires them into an `App`
(order-intake 2.design.md). `main.py` calls `build`; `app.py` runs what it returns."""

from __future__ import annotations

import logging

from assistant.app import App
from assistant.config import Config
from assistant.dependencies import check_dependencies
from assistant.health import Health
from assistant.intake_queue import EventQueue, SupabaseEventQueue
from assistant.order_assistant import OrderAssistant, Runner
from assistant.order_assistant.preorder import PreorderIntent
from assistant.order_assistant.status import IntentStatus
from assistant.order_assistant.voice import VoiceIntent
from assistant.order_publisher import SupabaseOrderPublisher
from assistant.shared.model_adapter import create_model_runtime
from assistant.shared.retry import RetryPolicy

log = logging.getLogger("assistant")


def build(config: Config, *, queue: EventQueue | None = None) -> App:
    """Create the event queue, the intents and the Order Assistant, wire them, and log what was wired. The Zalo reader
    is another app (`apps/zalo-reader`): it reaches the Assistant only through the queue (ADR-0027)."""
    p = config.publisher
    if queue is None:  # the restaurant of the key; a test brings its own
        queue = SupabaseEventQueue(p.supabase_url, p.api_key, timeout=p.timeout_seconds)
    retry = RetryPolicy(max_seconds=config.pipeline.retry_max_backoff_seconds)  # every outbound call's
    publisher = SupabaseOrderPublisher(config.publisher)

    zalo = PreorderIntent(
        IntentStatus("zalo"),
        include_own_messages=config.pipeline.include_own_messages,
        max_days_ahead=config.zalo.max_days_ahead,
    )
    voice = VoiceIntent(IntentStatus("voice"))
    models = {  # each use has its own route (ADR-0018)
        voice.name: create_model_runtime(config.voice.model_settings),
        zalo.name: create_model_runtime(config.zalo.model_settings),
    }
    # Voice first: a chef is waiting at the board and the command's deadline is running (ADR-0019 rule 4).
    assistant = OrderAssistant(
        [voice, zalo],
        models,
        publisher,
        max_attempts=config.pipeline.max_attempts,
        retry=retry,
    )
    runner = Runner(queue, assistant)
    _log_wiring(config, queue, publisher)
    health = Health(runner, lambda: check_dependencies(config), max_silence=_longest_step(config))
    return App(runner, assistant, publisher, queue, health)


def _longest_step(config: Config) -> float:
    """Seconds the runner can be busy with one event and not hang: the model call, then the `POST`. A timeout counts
    twice, as it limits the connection and the answer separately. The `POST` needs far less than that to connect, at
    most `CONNECT_TIMEOUT_SECONDS` for each address of the host. What is left, and 30 s more, is for a host with many
    silent addresses and for the name lookup, which no timeout of ours limits."""
    model = max(config.zalo.timeout_seconds, config.voice.llm_timeout_seconds)
    return 2 * (model + config.publisher.timeout_seconds) + 30


def _log_wiring(config: Config, queue: EventQueue, publisher: SupabaseOrderPublisher) -> None:
    """One line for each part. Of a model only its provider and name (preorder 9.11, voice-commands 9.8)."""
    log.info(
        "wired queue=%s publisher=%s supabase_url=%s max_attempts=%d retry_max_backoff=%gs",
        type(queue).__name__,
        type(publisher).__name__,
        config.publisher.supabase_url,
        config.pipeline.max_attempts,
        config.pipeline.retry_max_backoff_seconds,
    )
    log.info("wired intent=voice provider=%s model=%s", config.voice.provider, config.voice.model)
    log.info(
        "wired intent=zalo provider=%s model=%s include_own=%s max_days_ahead=%d",
        config.zalo.provider,
        config.zalo.model,
        config.pipeline.include_own_messages,
        config.zalo.max_days_ahead,
    )

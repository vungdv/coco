"""T6: wiring, clean start and stop."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from tests.config_env import CLOUDFLARE_ENV, VOICE_ON, env
from zalo_order_assistant.config import Config
from zalo_order_assistant.main import build, log_startup
from zalo_order_assistant.shared.model_adapter import ModelRuntime
from zalo_order_assistant.zalo_reader import ZaloReader


def test_wiring(tmp_path):
    app = build(Config.from_env(env(tmp_path)))
    assert isinstance(app.reader, ZaloReader)
    # the reader reports to the Zalo channel, which puts messages in the queue the Order Assistant takes from
    assert app.reader._mediator is app.channel and app.channel._consumer is app.runner
    assert app.runner.assistant is app.assistant and app.assistant.publisher is app.publisher
    assert app.assistant.queue is app.queue and app.channel._queue is app.queue
    assert list(app.assistant.intents) == ["inbox.zalo"] and app.voice is None
    assert app.assistant.intents["inbox.zalo"].status is app.status
    assert (tmp_path / "intake.db").exists()
    app.queue.shutdown()


def test_given_voice_off_when_built_then_no_voice_part_is_wired_and_its_inbox_is_not_listed(tmp_path):
    """Risk: with voice off, a voice part is still built and listens or claims, or the voice events left in the file
    hold Zalo up (order-intake 3.10; ADR-0020 `VoiceWiring.off()`)."""
    app = build(Config.from_env(env(tmp_path, VOICE_COMMANDS="0")), reader_factory=lambda _m: ReplaySource())
    assert list(app.assistant.intents) == ["inbox.zalo"]  # `inbox.voice` is not listed, so it is left alone
    assert app.runner.statuses == (app.status,) and app.voice is None
    app.queue.shutdown()


def test_given_voice_on_when_built_then_each_voice_part_is_wired_to_the_same_queue_runner_and_status(tmp_path):
    """Risk: one voice part is left out of the wiring, so commands are claimed but never handled, handled but never
    answered, or their state never reaches the console (ADR-0020 `VoiceWiring.on()`)."""
    app = build(Config.from_env(env(tmp_path, **VOICE_ON)), reader_factory=lambda _m: ReplaySource())
    voice = app.assistant.intents["inbox.voice"]
    assert list(app.assistant.intents) == ["inbox.voice", "inbox.zalo"]  # voice first (ADR-0019 rule 4)
    assert app.runner.statuses == (app.status, voice.status)
    assert app.voice is not None and app.voice.channel._queue is app.queue
    assert app.voice._set_state == voice.status.set
    app.queue.shutdown()


class ReplaySource:
    def __init__(self):
        self.started = threading.Event()
        self.stopped = False

    def start(self):
        self.started.set()

    def stop(self):
        self.stopped = True


def test_starts_and_stops_cleanly(tmp_path):
    source = ReplaySource()
    lines: list[str] = []
    app = build(Config.from_env(env(tmp_path)), on_status=lines.append, reader_factory=lambda _m: source)
    t = threading.Thread(target=app.run)
    t.start()
    assert source.started.wait(2)
    app.runner.stop()
    t.join(5)
    assert not t.is_alive() and source.stopped
    assert lines and lines[0].startswith("reader=STARTING pipeline=OK")


def test_missing_config_exits_with_a_message(tmp_path):
    r = subprocess.run(
        [sys.executable, "-m", "zalo_order_assistant.main"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        timeout=60,
    )
    assert r.returncode == 2 and "SUPABASE_URL" in r.stderr


def test_given_hosted_provider_then_startup_log_shows_provider_and_model_only(tmp_path, caplog):  # 9.11, 9.10
    config = Config.from_env(env(tmp_path, **CLOUDFLARE_ENV))
    with caplog.at_level(logging.INFO):
        log_startup(config)
    line = caplog.text
    assert "provider=cloudflare" in line and f"model={config.zalo.model}" in line
    assert "cf-TOKEN-1234" not in line and "acct-1" not in line


def test_given_hosted_provider_then_the_wired_extractor_uses_the_hosted_client(tmp_path):  # 9.1
    app = build(Config.from_env(env(tmp_path, **CLOUDFLARE_ENV)))
    assert route(app.assistant.intents["inbox.zalo"].model) == "cloudflare"


def route(runtime: object) -> str:
    """Which provider a use's model runtime calls, checked on the Pydantic AI model it built."""
    from pydantic_ai.models.cloudflare import CloudflareChatModel
    from pydantic_ai.models.openai import OpenAIChatModel

    assert isinstance(runtime, ModelRuntime)
    if isinstance(runtime.model, CloudflareChatModel):
        return "cloudflare"
    assert isinstance(runtime.model, OpenAIChatModel) and "/v1" in str(runtime.model.base_url)
    return "ollama"


def test_given_voice_on_and_no_voice_provider_then_voice_is_local_whatever_zalo_uses(tmp_path):  # 9.2
    c = Config.from_env(env(tmp_path, **CLOUDFLARE_ENV, **VOICE_ON))
    assert (c.zalo.provider, c.voice.provider, c.voice.model) == ("cloudflare", "ollama", "qwen2.5:7b-instruct")
    app = build(c, reader_factory=lambda _m: ReplaySource())
    assert route(app.assistant.intents["inbox.zalo"].model) == "cloudflare"
    assert route(app.assistant.intents["inbox.voice"].model) == "ollama"
    assert app.voice is not None and app.voice.channel._queue is app.queue  # order-intake slice 2: one intake queue
    app.queue.shutdown()


def test_given_voice_on_and_an_outcome_the_board_has_not_got_then_it_is_answered_after_a_restart(tmp_path):
    """Risk: a voice command handled before a crash is never answered, because nobody listens at recover()
    (order-intake 3.6)."""
    from datetime import datetime

    from zalo_order_assistant.contracts import outcome as outcome_event
    from zalo_order_assistant.contracts.outcome import Outcome
    from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
    from zalo_order_assistant.contracts.voice_command import Command, to_event
    from zalo_order_assistant.events import VN_TZ
    from zalo_order_assistant.intake_queue import open_queue

    c = Config.from_env(env(tmp_path, **VOICE_ON))
    q = open_queue(c.pipeline.queue_db_path)
    q.enqueue(
        "inbox.voice", to_event(Command("c1", "t", "2026-12-13", datetime(2026, 12, 13, tzinfo=VN_TZ)), "tp", 0.0)
    )
    d = q.dequeue(["inbox.voice"])
    done = Outcome(OutcomeStatus.DONE, "", "o1", {"op": "add"})
    q.ack(d, publish=[("replies.voice", outcome_event.to_event(d.event, "voice", done))])
    q.shutdown()
    app = build(c, reader_factory=lambda _m: ReplaySource())
    assert app.queue.recover() == 0 and app.queue.depth("replies.voice") == 1
    assert app.voice is not None and app.voice.channel.holding()
    app.queue.shutdown()


def test_given_voice_off_with_a_voice_command_left_in_the_file_then_zalo_is_not_held_and_a_warning_counts_it(
    tmp_path, caplog
):
    """Risk: voice is turned off while `intake.db` still holds a voice command, and Zalo intake stops silently
    behind it (order-intake 3.10)."""
    from datetime import datetime

    from zalo_order_assistant.contracts.outcome import Outcome
    from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
    from zalo_order_assistant.contracts.voice_command import Command, to_event
    from zalo_order_assistant.events import VN_TZ
    from zalo_order_assistant.intake_queue import CloudEvent, open_queue

    c = Config.from_env(env(tmp_path))
    assert not c.voice.enabled
    q = open_queue(c.pipeline.queue_db_path)
    command = Command("c1", "Lê Hương, 4 suất", "2026-12-13", datetime(2026, 12, 13, tzinfo=VN_TZ))
    q.enqueue("inbox.voice", to_event(command, "tp", 0.0))
    q.enqueue(
        "inbox.zalo",
        CloudEvent(id="g1/1", source="/channels/zalo/g1", type="intake.zalo.test.v1", time=datetime.now(VN_TZ)),
    )
    q.shutdown()
    source = ReplaySource()
    app = build(c, reader_factory=lambda _m: source)
    taken: list[str] = []
    zalo = app.assistant.intents["inbox.zalo"]
    zalo.open = lambda d: taken.append(d.event.id)  # the intent's first step, without a model
    zalo.admit = lambda case: Outcome(OutcomeStatus.SKIPPED, "test")
    zalo.settled = lambda *a: None
    t = threading.Thread(target=app.run)
    with caplog.at_level(logging.WARNING):
        t.start()
        assert source.started.wait(2)
        for _ in range(200):
            if taken:
                break
            threading.Event().wait(0.01)
        app.runner.stop()
        t.join(5)
    assert taken == ["g1/1"]
    assert "voice_events_held voice=OFF open=1 unacked=0" in caplog.text and "Lê Hương" not in caplog.text
    q = open_queue(c.pipeline.queue_db_path)
    assert q.depth("inbox.voice") == 1  # kept, untouched, for a start with voice on
    q.shutdown()


def test_given_voice_hosted_and_zalo_local_then_each_use_gets_its_own_client(tmp_path):  # 9.1
    c = Config.from_env(
        env(tmp_path, **CLOUDFLARE_ENV | {"LLM_PROVIDER": "ollama"}, VOICE_LLM_PROVIDER="cloudflare", **VOICE_ON)
    )
    app = build(c, reader_factory=lambda _m: ReplaySource())
    assert route(app.assistant.intents["inbox.zalo"].model) == "ollama"
    assert route(app.assistant.intents["inbox.voice"].model) == "cloudflare"
    app.queue.shutdown()


def test_given_voice_hosted_then_startup_log_shows_voice_provider_and_model_only(tmp_path, caplog):  # voice 9.8
    c = Config.from_env(env(tmp_path, VOICE_LLM_PROVIDER="cloudflare", **VOICE_ON, **CLOUDFLARE_ENV))
    with caplog.at_level(logging.INFO):
        log_startup(c)
    assert f"voice provider=cloudflare model={c.voice.model}" in caplog.text
    assert "cf-TOKEN-1234" not in caplog.text and "acct-1" not in caplog.text


def test_given_voice_off_then_startup_log_has_no_voice_provider_line(tmp_path, caplog):
    with caplog.at_level(logging.INFO):
        log_startup(Config.from_env(env(tmp_path)))
    assert "voice provider=" not in caplog.text


def test_given_a_setting_only_the_model_runtime_can_check_then_the_start_stops_with_a_configuration_error(
    monkeypatch, capsys
):
    """Risk: a bad OLLAMA_URL found while building ends the start with a raw traceback instead of naming the setting
    (zalo-intake 9.3). The real .env is not read."""
    import zalo_order_assistant.main as main_module

    def bad_build(*args, **kwargs):
        raise ValueError("OLLAMA_URL is not a valid address")

    monkeypatch.setattr(main_module, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(main_module.Config, "from_env", classmethod(lambda cls: SimpleNamespace(secrets=[])))
    monkeypatch.setattr(main_module, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(main_module, "log_startup", lambda config: None)
    monkeypatch.setattr(main_module, "build", bad_build)
    with pytest.raises(SystemExit) as e:
        main_module.main()
    assert e.value.code == 2
    assert "configuration error: OLLAMA_URL is not a valid address" in capsys.readouterr().err


def test_given_settings_with_voice_on_then_each_reaches_the_part_that_uses_it(tmp_path):
    """Risk: a setting is read but never handed on, or the voice channel's state never reaches the console."""
    settings = {
        "INCLUDE_OWN_MESSAGES": "true",
        "MAX_DAYS_AHEAD": "14",
        "RETRY_MAX_BACKOFF_SECONDS": "7",
        "VOICE_POLL_SECONDS": "9",
    }
    lines: list[str] = []
    app = build(
        Config.from_env(env(tmp_path, **VOICE_ON, **settings)),
        on_status=lines.append,
        reader_factory=lambda _m: ReplaySource(),
    )
    zalo, voice = app.assistant.intents["inbox.zalo"], app.assistant.intents["inbox.voice"]
    assert zalo.include_own_messages and zalo.max_days_ahead == 14
    assert app.assistant.retry.max_seconds == 7 and app.voice._retry is app.assistant.retry  # one retry policy
    assert app.voice._poll_seconds == 9
    app.voice._set_state("PUBLISHER_UNAVAILABLE")  # what the channel does when a claim or an ack fails
    assert lines == ["voice=PUBLISHER_UNAVAILABLE"] and voice.status.state == "PUBLISHER_UNAVAILABLE"
    app.queue.shutdown()


def test_given_voice_on_when_the_assistant_stops_then_the_voice_channel_has_stopped_too(tmp_path):
    """Risk: the voice thread goes on claiming and acking against a queue that is already closed."""
    source = ReplaySource()
    app = build(Config.from_env(env(tmp_path, **VOICE_ON)), reader_factory=lambda _m: source)
    t = threading.Thread(target=app.run)
    t.start()
    assert source.started.wait(2)
    app.runner.stop()
    t.join(10)
    assert not t.is_alive() and source.stopped and not app.voice._thread.is_alive()

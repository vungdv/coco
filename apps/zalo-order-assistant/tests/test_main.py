"""T6: configuration, wiring, secret redaction, clean start and stop."""

from __future__ import annotations

import io
import logging
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from zalo_order_assistant.main import Config, PipelineConfig, RedactSecrets, build, env_bool, log_startup, setup_logging
from zalo_order_assistant.order_assistant.voice import VoiceConfig
from zalo_order_assistant.shared.model_adapter import ModelRuntime
from zalo_order_assistant.zalo_reader import ZaloReader

ENV = {"SUPABASE_URL": "http://127.0.0.1:9/", "SUPABASE_API_KEY": "sk-live-VERY-SECRET"}


def env(tmp_path: Path, **extra) -> dict[str, str]:
    paths = {
        "AUDIT_DB_PATH": str(tmp_path / "audit.db"),
        "STATE_DB_PATH": str(tmp_path / "acked.db"),
        "QUEUE_DB_PATH": str(tmp_path / "intake.db"),
    }
    return ENV | paths | extra


def test_defaults_match_the_spec(tmp_path):
    c = Config.from_env(env(tmp_path))
    assert (c.pipeline.max_attempts, c.pipeline.retry_max_backoff_seconds, c.pipeline.include_own_messages) == (
        5,
        60.0,
        False,
    )
    assert (c.reader.zalo_chat, c.reader.backfill_days, c.reader.poll_interval_seconds) == ("", 3.0, 2.0)
    assert (c.zalo.ollama_url, c.zalo.ollama_model, c.zalo.timeout_seconds) == (
        "http://localhost:11434",
        "qwen2.5:7b-instruct",
        20.0,
    )
    assert c.zalo.max_days_ahead == 31 and c.publisher.supabase_url == "http://127.0.0.1:9"
    assert "VERY-SECRET" not in repr(c)
    assert PipelineConfig().queue_db_path == Path("./data/intake.db")


def test_overrides(tmp_path):
    c = Config.from_env(
        env(
            tmp_path,
            MAX_ATTEMPTS="3",
            INCLUDE_OWN_MESSAGES="true",
            ZALO_CHAT="Bếp",
            MAX_DAYS_AHEAD="14",
            RETRY_MAX_BACKOFF_SECONDS="30",
        )
    )
    assert (c.pipeline.max_attempts, c.pipeline.include_own_messages, c.reader.zalo_chat) == (3, True, "Bếp")
    assert (c.zalo.max_days_ahead, c.pipeline.retry_max_backoff_seconds) == (14, 30.0)


def test_supabase_settings_are_required():
    with pytest.raises(ValueError, match="SUPABASE_URL"):
        Config.from_env({})


@pytest.mark.parametrize("v,b", [("true", True), ("1", True), ("no", False), ("", False), (None, False)])
def test_env_bool(v, b):
    assert env_bool(v, False) is b


def test_bad_values_are_rejected():
    with pytest.raises(ValueError):
        env_bool("maybe", False)
    with pytest.raises(ValueError):
        PipelineConfig.from_env({"MAX_ATTEMPTS": "0"})


def test_wiring(tmp_path):
    app = build(Config.from_env(env(tmp_path)))
    assert isinstance(app.reader, ZaloReader)
    # the reader reports to the Zalo channel, which puts messages in the queue the Order Assistant takes from
    assert app.reader._mediator is app.channel and app.channel._consumer is app.runner
    assert app.runner.assistant is app.assistant and app.assistant.publisher is app.publisher
    assert app.assistant.queue is app.queue and app.channel._queue is app.queue
    assert list(app.assistant.intents) == ["zalo"] and app.voice is None
    assert app.assistant.intents["zalo"].status is app.status
    assert (tmp_path / "intake.db").exists()
    app.queue.shutdown()


def test_secrets_are_redacted_from_every_log_line():
    out = io.StringIO()
    handler = setup_logging(["sk-live-VERY-SECRET"], stream=out)
    try:
        logging.getLogger("x").error("key=%s", "sk-live-VERY-SECRET")
        try:
            raise RuntimeError("header x-api-key: sk-live-VERY-SECRET")
        except RuntimeError:
            logging.getLogger("x").exception("boom")
    finally:
        logging.getLogger().removeHandler(handler)
    text = out.getvalue()
    assert "VERY-SECRET" not in text and text.count("***") >= 2


def test_redact_filter_ignores_short_values():
    assert RedactSecrets(["", "ab"]).secrets == []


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


CLOUDFLARE_ENV = {
    "LLM_PROVIDER": "cloudflare",
    "CLOUDFLARE_ACCOUNT_ID": "acct-1",
    "CLOUDFLARE_API_TOKEN": "cf-TOKEN-1234",
}


def test_given_no_provider_then_the_local_model_is_used(tmp_path):  # 9.2
    c = Config.from_env(env(tmp_path))
    assert (c.zalo.provider, c.zalo.model) == ("ollama", "qwen2.5:7b-instruct")
    assert c.secrets == ["sk-live-VERY-SECRET"]


def test_given_hosted_provider_then_its_token_is_a_secret_and_hidden_from_repr(tmp_path):  # 9.1, 9.10
    c = Config.from_env(env(tmp_path, **CLOUDFLARE_ENV))
    assert c.zalo.provider == "cloudflare" and c.zalo.model.startswith("@cf/")
    assert "cf-TOKEN-1234" in c.secrets and "cf-TOKEN-1234" not in repr(c)


def test_given_an_unknown_provider_then_start_fails_naming_the_setting(tmp_path):  # 9.3
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        Config.from_env(env(tmp_path, LLM_PROVIDER="openai"))


@pytest.mark.parametrize("missing", ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"])
def test_given_hosted_provider_without_credentials_then_start_fails_naming_it(tmp_path, missing):  # 9.4
    with pytest.raises(ValueError, match=missing):
        Config.from_env(env(tmp_path, **(CLOUDFLARE_ENV | {missing: ""})))


def test_given_hosted_provider_then_startup_log_shows_provider_and_model_only(tmp_path, caplog):  # 9.11, 9.10
    config = Config.from_env(env(tmp_path, **CLOUDFLARE_ENV))
    with caplog.at_level(logging.INFO):
        log_startup(config)
    line = caplog.text
    assert "provider=cloudflare" in line and f"model={config.zalo.model}" in line
    assert "cf-TOKEN-1234" not in line and "acct-1" not in line


def test_given_hosted_provider_then_the_wired_extractor_uses_the_hosted_client(tmp_path):  # 9.1
    app = build(Config.from_env(env(tmp_path, **CLOUDFLARE_ENV)))
    assert route(app.assistant.intents["zalo"].model) == "cloudflare"


def route(runtime: object) -> str:
    """Which provider a use's model runtime calls, checked on the Pydantic AI model it built."""
    from pydantic_ai.models.cloudflare import CloudflareChatModel
    from pydantic_ai.models.openai import OpenAIChatModel

    assert isinstance(runtime, ModelRuntime)
    if isinstance(runtime.model, CloudflareChatModel):
        return "cloudflare"
    assert isinstance(runtime.model, OpenAIChatModel) and "/v1" in str(runtime.model.base_url)
    return "ollama"


VOICE_ON = {"VOICE_COMMANDS": "1"}


def test_given_voice_on_and_no_voice_provider_then_voice_is_local_whatever_zalo_uses(tmp_path):  # 9.2
    c = Config.from_env(env(tmp_path, **CLOUDFLARE_ENV, **VOICE_ON))
    assert (c.zalo.provider, c.voice.provider, c.voice.model) == ("cloudflare", "ollama", "qwen2.5:7b-instruct")
    app = build(c, reader_factory=lambda _m: ReplaySource())
    assert route(app.assistant.intents["zalo"].model) == "cloudflare"
    assert route(app.assistant.intents["voice"].model) == "ollama"
    assert app.voice is not None and app.voice.channel._queue is app.queue  # order-intake slice 2: one intake queue
    app.queue.shutdown()


def test_given_voice_on_then_the_voice_channel_subscribes_to_the_queue_before_recover(tmp_path):
    """Risk: a voice command settled before a crash is never acked, because nobody listens at recover()
    (order-intake 3.6)."""
    from datetime import datetime

    from zalo_order_assistant.channels.voice import Command, to_event
    from zalo_order_assistant.events import VN_TZ
    from zalo_order_assistant.intake_queue import Outcome, SqliteIntakeQueue

    c = Config.from_env(env(tmp_path, **VOICE_ON))
    q = SqliteIntakeQueue(c.pipeline.queue_db_path)
    q.put(to_event(Command("c1", "t", "2026-12-13", datetime(2026, 12, 13, tzinfo=VN_TZ)), "tp", 0.0))
    q.take()
    q.settle("voice", "c1", Outcome("done", "", "o1", {"op": "add"}))
    q.shutdown()
    app = build(c, reader_factory=lambda _m: ReplaySource())
    assert app.queue.recover().redelivered == 1
    assert app.voice is not None and app.voice.channel.unacked() == 1
    app.queue.shutdown()


def test_given_voice_off_with_a_voice_command_left_in_the_file_then_zalo_is_not_held_and_a_warning_counts_it(
    tmp_path, caplog
):
    """Risk: voice is turned off while `intake.db` still holds a voice command, and Zalo intake stops silently
    behind it (order-intake 3.10)."""
    from datetime import datetime

    from zalo_order_assistant.channels.voice import Command, to_event
    from zalo_order_assistant.events import VN_TZ
    from zalo_order_assistant.intake_queue import IntakeEvent, Outcome, SqliteIntakeQueue, State

    c = Config.from_env(env(tmp_path))
    assert not c.voice.enabled
    q = SqliteIntakeQueue(c.pipeline.queue_db_path)
    q.put(to_event(Command("c1", "Lê Hương, 4 suất", "2026-12-13", datetime(2026, 12, 13, tzinfo=VN_TZ)), "tp", 0.0))
    q.put(IntakeEvent(id="g1/1", source="/channels/zalo/g1", type="intake.zalo.test.v1", time=datetime.now(VN_TZ)))
    q.shutdown()
    source = ReplaySource()
    app = build(c, reader_factory=lambda _m: source)
    taken: list[str] = []
    zalo = app.assistant.intents["zalo"]
    zalo.open = lambda rec: taken.append(rec.id)  # the intent's first step, without a model
    zalo.admit = lambda case: Outcome("skipped", "test")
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
    q = SqliteIntakeQueue(c.pipeline.queue_db_path)
    assert q.get("voice", "c1").state is State.QUEUED  # kept for a start with voice on
    q.shutdown()


def test_given_voice_hosted_and_zalo_local_then_each_use_gets_its_own_client(tmp_path):  # 9.1
    c = Config.from_env(
        env(tmp_path, **CLOUDFLARE_ENV | {"LLM_PROVIDER": "ollama"}, VOICE_LLM_PROVIDER="cloudflare", **VOICE_ON)
    )
    app = build(c, reader_factory=lambda _m: ReplaySource())
    assert route(app.assistant.intents["zalo"].model) == "ollama"
    assert route(app.assistant.intents["voice"].model) == "cloudflare"
    app.queue.shutdown()


def test_given_voice_models_then_voice_settings_win_over_zalo_ones(tmp_path):
    c = Config.from_env(
        env(
            tmp_path,
            **CLOUDFLARE_ENV,
            **VOICE_ON,
            VOICE_LLM_PROVIDER="cloudflare",
            VOICE_CLOUDFLARE_MODEL="@cf/v",
            CLOUDFLARE_MODEL="@cf/z",
            VOICE_OLLAMA_MODEL="v7",
            OLLAMA_MODEL="z7",
            VOICE_LLM_TIMEOUT_SECONDS="9",
        )
    )
    assert (c.voice.model, c.zalo.model, c.voice.llm_timeout_seconds) == ("@cf/v", "@cf/z", 9.0)


def test_given_voice_on_and_an_unknown_voice_provider_then_start_fails_naming_the_setting(tmp_path):  # voice 9.3
    with pytest.raises(ValueError, match="VOICE_LLM_PROVIDER"):
        Config.from_env(env(tmp_path, **VOICE_ON, VOICE_LLM_PROVIDER="openai"))


@pytest.mark.parametrize("missing", ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"])
def test_given_voice_hosted_without_credentials_then_start_fails_naming_it(tmp_path, missing):  # voice 9.3
    with pytest.raises(ValueError, match=missing):
        Config.from_env(env(tmp_path, **VOICE_ON, VOICE_LLM_PROVIDER="cloudflare", **(CLOUDFLARE_ENV | {missing: ""})))


def test_given_voice_off_then_the_voice_settings_are_not_read(tmp_path):  # voice 9.3
    c = Config.from_env(env(tmp_path, VOICE_COMMANDS="0", VOICE_LLM_PROVIDER="openai"))
    assert not c.voice.enabled


def test_given_voice_off_when_a_config_is_built_directly_then_a_bad_provider_is_not_checked():  # voice 9.3
    assert not VoiceConfig(enabled=False, provider="openai").enabled
    with pytest.raises(ValueError, match="VOICE_LLM_PROVIDER"):
        VoiceConfig(enabled=True, provider="openai")


def test_given_voice_hosted_then_its_token_is_redacted_and_hidden_from_repr(tmp_path):  # voice 9.7
    c = Config.from_env(
        env(tmp_path, VOICE_LLM_PROVIDER="cloudflare", **VOICE_ON, **CLOUDFLARE_ENV | {"LLM_PROVIDER": "ollama"})
    )
    assert c.voice.cloudflare_api_token in c.secrets and "cf-TOKEN-1234" not in repr(c)
    assert len(c.secrets) == len(set(c.secrets))
    out = io.StringIO()
    setup_logging(c.secrets, stream=out)
    logging.getLogger("x").error("boom %s", "cf-TOKEN-1234")
    assert "cf-TOKEN-1234" not in out.getvalue()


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
    zalo, voice = app.assistant.intents["zalo"], app.assistant.intents["voice"]
    assert zalo.include_own_messages and zalo.max_days_ahead == 14
    assert app.assistant.retry.max_seconds == 7 and app.voice._retry is app.assistant.retry  # one retry policy
    assert app.voice._poll_seconds == 9 and app.voice._wake == app.runner.wake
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

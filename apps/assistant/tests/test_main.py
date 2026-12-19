"""T6: wiring, clean start and stop."""

from __future__ import annotations

import logging
import signal
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from assistant.config import Config
from assistant.contracts.voice_command import COMMAND_V1
from assistant.contracts.zalo_message import MESSAGE_V1
from assistant.intake_queue import QueueUnreachable
from assistant.intake_queue.testing import InMemoryEventQueue
from assistant.main import build, log_startup
from assistant.shared.model_adapter import ModelRuntime
from tests.config_env import CLOUDFLARE_ENV, env


def test_wiring():
    app = build(Config.from_env(env()))
    # the Zalo reader is another app (ADR-0027): the Assistant holds none, and reads its messages from the queue
    assert not hasattr(app, "reader") and not hasattr(app, "channel")
    assert app.runner.assistant is app.assistant and app.assistant.publisher is app.publisher
    assert app.runner.queue is app.queue
    assert list(app.assistant.intents) == [COMMAND_V1, MESSAGE_V1]
    assert [s.name for s in app.statuses] == ["zalo", "voice"]
    assert [app.assistant.intents[t].status for t in (MESSAGE_V1, COMMAND_V1)] == list(app.statuses)
    app.queue.shutdown()


def test_when_built_then_each_voice_part_is_wired_to_the_same_queue_runner_and_status():
    """Risk: one voice part is left out of the wiring, so commands are claimed but never handled, handled but never
    answered, or their state never reaches the console (ADR-0020 `VoiceWiring.on()`)."""
    lines: list[str] = []
    app = build(Config.from_env(env()), on_status=lines.append)
    voice = app.assistant.intents[COMMAND_V1]
    assert list(app.assistant.intents) == [COMMAND_V1, MESSAGE_V1]  # voice first (ADR-0019 rule 4)
    voice.status.set("EXTRACTOR_UNAVAILABLE")
    assert lines == ["voice=EXTRACTOR_UNAVAILABLE"]
    app.queue.shutdown()


def test_starts_and_stops_cleanly():
    lines: list[str] = []
    app = build(
        Config.from_env(env()),
        on_status=lines.append,
        queue=InMemoryEventQueue(),
    )
    t = threading.Thread(target=app.run)
    t.start()
    app.runner.stop()
    t.join(5)
    assert not t.is_alive()
    assert lines == ["zalo=OK", "voice=OK"]


class Down(InMemoryEventQueue):
    """The queue while Supabase is unreachable."""

    def consume(self, queues, *, wait=0):
        raise QueueUnreachable("down")

    def depth(self, queue):
        raise QueueUnreachable("down")


def test_given_supabase_is_unreachable_at_the_start_then_the_app_waits_and_does_not_end():
    """Risk: the Assistant dies when it is started during an outage, instead of waiting it out (ADR-0031)."""

    lines: list[str] = []
    waits: list[float] = []
    app = build(Config.from_env(env()), on_status=lines.append, queue=Down())

    def wait(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 2:
            app.runner.stop()

    app.runner._sleep = wait
    app.run()
    assert waits == [2, 4] and lines == ["zalo=OK", "voice=OK"]


@pytest.mark.parametrize("event_type", [MESSAGE_V1, COMMAND_V1])
def test_given_supabase_is_unreachable_when_a_send_fails_then_the_status_still_shows_it(event_type):
    """Risk: showing the failure asks the system that failed. The try then ends in an error, its event is not handed
    back, and it holds up every event behind it until its lease ends (ADR-0031)."""
    lines: list[str] = []
    app = build(Config.from_env(env()), on_status=lines.append, queue=Down())
    intent = app.assistant.intents[event_type]
    intent.status.set("PUBLISHER_UNAVAILABLE")
    assert lines == [f"{intent.name}=PUBLISHER_UNAVAILABLE"]


def test_given_a_slow_try_when_stopped_twice_then_the_second_signal_ends_the_process():
    """Risk: the first Ctrl+C waits for a slow model call, and nothing but `kill -9` gets the terminal back."""
    script = (
        "import time\n"
        "from assistant.main import stop_on_signal\n"
        "stop_on_signal(lambda: print('asked', flush=True))\n"
        "print('ready', flush=True)\n"
        "time.sleep(30)\n"  # the try: it does not look at the stop
    )
    p = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout is not None and p.stdout.readline() == "ready\n"
        p.send_signal(signal.SIGINT)
        assert p.stdout.readline() == "asked\n" and p.poll() is None
        p.send_signal(signal.SIGINT)
        assert p.wait(5) == -signal.SIGINT
    finally:
        p.kill()


def test_missing_config_exits_with_a_message(tmp_path):
    r = subprocess.run(
        [sys.executable, "-m", "assistant.main"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        timeout=60,
    )
    assert r.returncode == 2 and "SUPABASE_URL" in r.stderr


def test_given_hosted_provider_then_startup_log_shows_provider_and_model_only(caplog):  # 9.11, 9.10
    config = Config.from_env(env(**CLOUDFLARE_ENV))
    with caplog.at_level(logging.INFO):
        log_startup(config)
    line = caplog.text
    assert "provider=cloudflare" in line and f"model={config.zalo.model}" in line
    assert "cf-TOKEN-1234" not in line and "acct-1" not in line


def test_given_hosted_provider_then_the_wired_extractor_uses_the_hosted_client():  # 9.1
    app = build(Config.from_env(env(**CLOUDFLARE_ENV)))
    assert route(app.assistant.intents[MESSAGE_V1].model) == "cloudflare"


def route(runtime: object) -> str:
    """Which provider a use's model runtime calls, checked on the Pydantic AI model it built."""
    from pydantic_ai.models.cloudflare import CloudflareChatModel
    from pydantic_ai.models.openai import OpenAIChatModel

    assert isinstance(runtime, ModelRuntime)
    if isinstance(runtime.model, CloudflareChatModel):
        return "cloudflare"
    assert isinstance(runtime.model, OpenAIChatModel) and "/v1" in str(runtime.model.base_url)
    return "ollama"


def test_given_voice_on_and_no_voice_provider_then_voice_is_local_whatever_zalo_uses():  # 9.2
    c = Config.from_env(env(**CLOUDFLARE_ENV))
    assert (c.zalo.provider, c.voice.provider, c.voice.model) == ("cloudflare", "ollama", "qwen2.5:7b-instruct")
    app = build(c)
    assert route(app.assistant.intents[MESSAGE_V1].model) == "cloudflare"
    assert route(app.assistant.intents[COMMAND_V1].model) == "ollama"
    app.queue.shutdown()


def test_given_voice_hosted_and_zalo_local_then_each_use_gets_its_own_client():  # 9.1
    c = Config.from_env(env(**CLOUDFLARE_ENV | {"LLM_PROVIDER": "ollama"}, VOICE_LLM_PROVIDER="cloudflare"))
    app = build(c)
    assert route(app.assistant.intents[MESSAGE_V1].model) == "ollama"
    assert route(app.assistant.intents[COMMAND_V1].model) == "cloudflare"
    app.queue.shutdown()


def test_given_voice_hosted_then_startup_log_shows_voice_provider_and_model_only(caplog):  # voice 9.8
    c = Config.from_env(env(VOICE_LLM_PROVIDER="cloudflare", **CLOUDFLARE_ENV))
    with caplog.at_level(logging.INFO):
        log_startup(c)
    assert f"voice provider=cloudflare model={c.voice.model}" in caplog.text
    assert "cf-TOKEN-1234" not in caplog.text and "acct-1" not in caplog.text


def test_given_a_setting_only_the_model_runtime_can_check_then_the_start_stops_with_a_configuration_error(
    monkeypatch, capsys
):
    """Risk: a bad OLLAMA_URL found while building ends the start with a raw traceback instead of naming the setting
    (preorder 9.3). The real .env is not read."""
    import assistant.main as main_module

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


def test_given_settings_with_voice_on_then_each_reaches_the_part_that_uses_it():
    """Risk: a setting is read but never handed on, or the voice channel's state never reaches the console."""
    settings = {
        "INCLUDE_OWN_MESSAGES": "true",
        "MAX_DAYS_AHEAD": "14",
        "RETRY_MAX_BACKOFF_SECONDS": "7",
    }
    lines: list[str] = []
    app = build(
        Config.from_env(env(**settings)),
        on_status=lines.append,
    )
    zalo, voice = app.assistant.intents[MESSAGE_V1], app.assistant.intents[COMMAND_V1]
    assert zalo.include_own_messages and zalo.max_days_ahead == 14
    assert app.assistant.retry.max_seconds == 7
    voice.status.set("PUBLISHER_UNAVAILABLE")  # what the Order Assistant does when the Order API refuses a line
    assert lines == ["voice=PUBLISHER_UNAVAILABLE"] and voice.status.state == "PUBLISHER_UNAVAILABLE"
    app.queue.shutdown()

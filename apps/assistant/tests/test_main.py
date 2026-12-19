"""T6: wiring, clean start and stop."""

from __future__ import annotations

import io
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
from assistant.main import build, stop_on_signal
from assistant.shared.model_adapter import ModelRuntime
from tests.config_env import CLOUDFLARE_ENV, env


def test_wiring():
    app = build(Config.from_env(env()))
    # the Zalo reader is another app (ADR-0027): the Assistant holds none, and reads its messages from the queue
    assert not hasattr(app, "reader") and not hasattr(app, "channel")
    assert app.runner.assistant is app.assistant and app.assistant.publisher is app.publisher
    assert app.runner.queue is app.queue
    assert list(app.assistant.intents) == [COMMAND_V1, MESSAGE_V1]
    assert [i.status.name for i in app.assistant.intents.values()] == ["voice", "zalo"]
    app.queue.shutdown()


def test_when_built_then_the_log_says_what_was_wired(caplog):
    """Risk: the owner cannot tell which project, models and limits the Assistant runs with (preorder 8.1)."""
    with caplog.at_level(logging.INFO):
        app = build(Config.from_env(env(MAX_ATTEMPTS="3", VOICE_OLLAMA_MODEL="qwen3:4b")))
    assert [r.getMessage() for r in caplog.records if r.name == "assistant"] == [
        "wired queue=SupabaseEventQueue publisher=SupabaseOrderPublisher supabase_url=http://127.0.0.1:9"
        " max_attempts=3 retry_max_backoff=60s",
        "wired intent=voice provider=ollama model=qwen3:4b",
        "wired intent=zalo provider=ollama model=qwen2.5:7b-instruct include_own=False max_days_ahead=31",
    ]
    assert app.publisher._cfg.api_key not in caplog.text
    app.queue.shutdown()


def test_starts_and_stops_cleanly():
    app = build(Config.from_env(env()), queue=InMemoryEventQueue())
    t = threading.Thread(target=app.run)
    t.start()
    app.runner.stop()
    t.join(5)
    assert not t.is_alive()


class Down(InMemoryEventQueue):
    """The queue while Supabase is unreachable."""

    def consume(self, queues, *, wait=0):
        raise QueueUnreachable("down")

    def depth(self, queue):
        raise QueueUnreachable("down")


def test_given_supabase_is_unreachable_at_the_start_then_the_app_waits_and_does_not_end():
    """Risk: the Assistant dies when it is started during an outage, instead of waiting it out (ADR-0031)."""

    waits: list[float] = []
    app = build(Config.from_env(env()), queue=Down())

    def wait(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 2:
            app.runner.stop()

    app.runner._sleep = wait
    app.run()
    assert waits == [2, 4]


@pytest.mark.parametrize("event_type", [MESSAGE_V1, COMMAND_V1])
def test_given_supabase_is_unreachable_when_a_send_fails_then_the_log_still_shows_it(event_type, caplog):
    """Risk: showing the failure asks the system that failed. The try then ends in an error, its event is not handed
    back, and it holds up every event behind it until its lease ends (ADR-0031)."""
    app = build(Config.from_env(env()), queue=Down())
    intent = app.assistant.intents[event_type]
    intent.status.set("PUBLISHER_UNAVAILABLE")
    assert f"channel={intent.name} state=PUBLISHER_UNAVAILABLE" in caplog.text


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


def test_given_a_signal_during_a_log_line_then_the_stop_is_still_heard(monkeypatch, caplog):
    """Risk: Python refuses a write to stderr inside another one, so the handler's own log line fails. The stop is
    then lost, and the Assistant runs on as if nobody had asked."""
    asked = []

    class Console(io.RawIOBase):
        written = b""

        def writable(self):
            return True

        def write(self, data):
            first, self.written = not self.written, self.written + bytes(data)
            if first:
                signal.raise_signal(signal.SIGTERM)  # arrives in the middle of this write
            return len(data)

    console = Console()
    stderr = io.TextIOWrapper(io.BufferedWriter(console), write_through=True)
    handler = logging.StreamHandler(stderr)
    log = logging.getLogger("assistant")
    before = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    monkeypatch.setattr(sys, "stderr", stderr)
    log.addHandler(handler)
    caplog.set_level(logging.INFO, "assistant")
    try:
        stop_on_signal(lambda: asked.append(True))
        log.error("the line in progress")  # and nothing is raised here, so the runner goes on to its clean end
    finally:
        log.removeHandler(handler)
        for s, previous in before.items():
            signal.signal(s, previous)
    assert asked == [True]
    stderr.flush()
    assert b"reentrant call" in console.written  # the handler's line did fail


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
        build(config)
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
        build(c)
    assert f"intent=voice provider=cloudflare model={c.voice.model}" in caplog.text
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
    monkeypatch.setattr(main_module, "build", bad_build)
    with pytest.raises(SystemExit) as e:
        main_module.main()
    assert e.value.code == 2
    assert "configuration error: OLLAMA_URL is not a valid address" in capsys.readouterr().err


def test_given_settings_with_voice_on_then_each_reaches_the_part_that_uses_it():
    """Risk: a setting is read but never handed on."""
    settings = {
        "INCLUDE_OWN_MESSAGES": "true",
        "MAX_DAYS_AHEAD": "14",
        "RETRY_MAX_BACKOFF_SECONDS": "7",
    }
    app = build(Config.from_env(env(**settings)))
    zalo = app.assistant.intents[MESSAGE_V1]
    assert zalo.include_own_messages and zalo.max_days_ahead == 14
    assert app.assistant.retry.max_seconds == 7
    app.queue.shutdown()

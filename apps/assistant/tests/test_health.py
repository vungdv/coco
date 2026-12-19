"""Liveness and readiness (ADR-0033, preorder 8.8-8.10), asked over HTTP as a monitor does."""

from __future__ import annotations

import logging
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import requests

from assistant.app_factory import build
from assistant.config import Config
from assistant.contracts.queues import inbox
from assistant.contracts.zalo_message import MESSAGE_V1
from assistant.health import Health, HealthServer
from assistant.intake_queue import CloudEvent, QueueUnreachable
from assistant.intake_queue.testing import InMemoryEventQueue
from assistant.order_assistant import Runner
from assistant.order_assistant.preorder.prompt import PreorderAnswer
from tests.config_env import env
from tests.outside import MODEL, ORDERS

FINE = {"event_queue": None, "order_api": None}


class Loop:
    taking_events = True
    silent = 0.0

    def silent_seconds(self) -> float:
        return self.silent


def get(health: Health, path: str, method: str = "GET") -> requests.Response:
    with HealthServer(health, 0) as server:
        return requests.request(method, f"http://127.0.0.1:{server.port}{path}", timeout=5)


def test_given_a_working_assistant_then_it_is_alive_and_ready():
    health = Health(Loop(), lambda: FINE, max_silence=130)
    live, ready = get(health, "/livez"), get(health, "/readyz")
    assert (live.status_code, live.json()) == (200, {"status": "pass", "checks": {"runner": [{"status": "pass"}]}})
    assert ready.status_code == 200 and list(ready.json()["checks"]) == ["runner", "event_queue", "order_api"]
    assert ready.headers["content-type"] == "application/health+json" and ready.headers["cache-control"] == "no-store"


def test_given_a_dependency_is_down_then_it_is_not_ready_but_still_alive():
    """Risk: a supervisor restarts the Assistant again and again during an outage, which a restart does not end."""
    health = Health(Loop(), lambda: FINE | {"order_api": "HTTP 503"}, max_silence=130)
    ready = get(health, "/readyz")
    assert ready.status_code == 503 and ready.json()["status"] == "fail"
    assert ready.json()["checks"]["order_api"] == [{"status": "fail", "output": "HTTP 503"}]
    assert ready.json()["checks"]["event_queue"] == [{"status": "pass"}]
    assert get(health, "/livez").status_code == 200


def test_given_a_loop_that_hangs_then_it_is_neither_alive_nor_ready():
    loop = Loop()
    loop.silent = 131
    health = Health(loop, lambda: FINE, max_silence=130)
    live = get(health, "/livez")
    assert live.status_code == 503 and live.json()["checks"]["runner"][0]["output"] == "no progress for 131s"
    assert get(health, "/readyz").status_code == 503


def test_given_a_loop_that_starts_or_stops_then_it_is_alive_but_not_ready():
    loop = Loop()
    loop.taking_events = False
    health = Health(loop, lambda: FINE, max_silence=130)
    assert get(health, "/livez").status_code == 200
    assert get(health, "/readyz").json()["checks"]["runner"] == [{"status": "fail", "output": "not taking events"}]


def test_given_many_probes_then_the_dependencies_are_asked_once(monkeypatch):
    """Risk: a monitor that asks every second loads Supabase and the model provider; or an old answer is kept."""
    asked = []
    health = Health(Loop(), lambda: asked.append(1) or FINE, max_silence=130)
    threads = [threading.Thread(target=health.ready) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(asked) == 1
    monkeypatch.setattr("assistant.health.CACHE_SECONDS", -1)
    health.ready()
    assert len(asked) == 2


def test_given_a_slow_dependency_check_then_livez_still_answers():
    """Risk: an outage that makes `/readyz` slow also fails `/livez`, so the Assistant is restarted."""
    asked, release = threading.Event(), threading.Event()

    def slow():
        asked.set()
        release.wait(5)
        return FINE

    with HealthServer(Health(Loop(), slow, max_silence=130), 0) as server:
        url = f"http://127.0.0.1:{server.port}"
        t = threading.Thread(target=requests.get, args=(f"{url}/readyz",), kwargs={"timeout": 10})
        t.start()
        assert asked.wait(5)
        assert requests.get(f"{url}/livez", timeout=2).status_code == 200
        release.set()
        t.join()


def test_given_head_or_an_unknown_path_then_http_rules_hold():
    health = Health(Loop(), lambda: FINE, max_silence=130)
    head, unknown = get(health, "/livez", "HEAD"), get(health, "/")
    assert head.status_code == 200 and head.content == b""
    assert unknown.status_code == 404 and unknown.headers["content-type"] == "application/problem+json"


def logged(caplog, event: str) -> logging.LogRecord | None:
    """The first record of `event`, which a server thread may log a moment later."""
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if record := next((r for r in list(caplog.records) if event in r.getMessage()), None):
            return record
        time.sleep(0.01)
    return None


def test_given_a_monitor_that_gave_up_then_it_is_a_debug_line_and_no_traceback(caplog, capsys):
    """Risk: during an outage, each probe of a monitor with a short timeout prints 20 lines past the log."""
    asked, gone = threading.Event(), threading.Event()

    def slow():
        asked.set()
        gone.wait(5)
        return FINE

    with caplog.at_level(logging.DEBUG), HealthServer(Health(Loop(), slow, max_silence=130), 0) as server:
        with socket.create_connection(("127.0.0.1", server.port)) as monitor:
            monitor.sendall(b"GET /readyz HTTP/1.0\r\n\r\n")
            assert asked.wait(5)
            monitor.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close at once
        gone.set()
        assert (record := logged(caplog, "health_client_gone")) and record.levelname == "DEBUG"
    assert capsys.readouterr().err == ""


def test_given_a_bug_in_a_request_then_it_is_logged_and_not_printed(caplog, capsys):
    """Risk: a traceback goes straight to stderr, past the filter that removes secrets."""

    def bug():
        raise RuntimeError("bug")

    with HealthServer(Health(Loop(), bug, max_silence=130), 0) as server:
        with pytest.raises(requests.ConnectionError):
            requests.get(f"http://127.0.0.1:{server.port}/readyz", timeout=5)
        assert (record := logged(caplog, "health_request_failed")) and record.exc_info
    assert capsys.readouterr().err == ""


# --- the runner's side ------------------------------------------------------------------------------------------------


class Down(InMemoryEventQueue):
    def consume(self, queues, *, wait=0):
        raise QueueUnreachable("down")


def test_given_the_app_runs_then_it_takes_events_until_it_is_stopped():
    app = build(Config.from_env(env()), queue=InMemoryEventQueue())
    seen = []
    step = app.runner.step

    def look(wait=0):
        seen.append(app.runner.taking_events)
        app.runner.stop()
        seen.append(app.runner.taking_events)
        return step(wait=0)

    app.runner.step = look
    assert not app.runner.taking_events
    app.run()
    assert seen == [True, False] and not app.runner.taking_events


def test_given_a_long_wait_for_the_queue_then_the_loop_is_not_silent(monkeypatch):
    """Risk: a wait of up to 60 s during an outage, or for a retry, looks like a hang."""
    now = [0.0]
    silences = []
    monkeypatch.setattr("assistant.order_assistant.runner.time.monotonic", lambda: now[0])
    app = build(Config.from_env(env()), queue=Down())

    def sleep(seconds):
        now[0] += seconds
        silences.append(app.runner.silent_seconds())

    monkeypatch.setattr("assistant.order_assistant.runner.time.sleep", sleep)
    for _ in range(6):
        app.runner.turn()
    assert now[0] > 100 and max(silences) <= app.runner.tick_seconds


@pytest.fixture
def clock(monkeypatch):
    """The runner's clock, moved by hand."""
    now = SimpleNamespace(t=0.0)
    monkeypatch.setattr("assistant.order_assistant.runner.time", SimpleNamespace(monotonic=lambda: now.t))
    return now


def test_given_an_idle_queue_then_the_loop_is_not_silent(clock):
    """Risk: a quiet afternoon looks like a hang, and the Assistant is restarted again and again."""

    class Idle(InMemoryEventQueue):
        def consume(self, queues, *, wait=0):
            clock.t += wait
            return None

    app = build(Config.from_env(env()), queue=Idle())
    for _ in range(200):
        app.runner.turn()
        assert app.health.live() == {"runner": None}
    assert clock.t > app.health.max_silence


def test_given_several_slow_steps_then_they_do_not_add_up_to_a_hang(clock):
    """Risk: each step is within the limit, but the runner notes its progress too seldom, and together they pass it."""
    silences = []

    def slow(result=None):
        clock.t += 100
        silences.append(runner.silent_seconds())
        return result

    queue = SimpleNamespace(
        consume=lambda queues, wait: slow(object()), publish=lambda name, event: slow(), ack=lambda event: slow()
    )
    settled = SimpleNamespace(publish=[("replies.a", None), ("replies.b", None)])
    assistant = SimpleNamespace(queues=[], process=lambda event: slow(settled), forget=lambda result: None)
    runner = Runner(queue, assistant)  # type: ignore[arg-type]
    runner.turn()
    assert silences == [100] * 5  # consume, the try, two outcomes, the ack


@pytest.mark.parametrize("timeout", ["30", "60"])
@pytest.mark.parametrize("call", ["consume", "send"])
def test_given_a_host_with_several_silent_addresses_then_the_loop_is_still_alive(monkeypatch, clock, call, timeout):
    """Risk: `requests` waits out its connect timeout on each address in turn. The sum looks like a hang, and the
    Assistant is restarted in the middle of an outage (preorder 8.9)."""
    addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (f"192.0.2.{i}", 443)) for i in range(4)]
    alive = []  # after each address

    def connect(sock, address):
        clock.t += sock.gettimeout()
        alive.append(app.health.live()["runner"] is None)
        raise TimeoutError

    def ask(*args, **kwargs):
        clock.t += 2 * app.assistant.intents[MESSAGE_V1].model.settings.timeout  # as slow as it can be: it connects,
        return PreorderAnswer(tool="record_order", op="add", qty=2)  # and it answers, both at the last moment

    queue = InMemoryEventQueue() if call == "send" else None  # None: the real one, which also calls Supabase
    app = build(Config.from_env(env(SUPABASE_URL="https://shop.example", PUBLISH_TIMEOUT_SECONDS=timeout)), queue=queue)
    if queue:
        data = {"text": "mai 2 phần", "sender": "A", "is_self": False}
        queue.publish(inbox("zalo"), CloudEvent("c/1", "/channels/zalo/c", MESSAGE_V1, datetime.now(UTC), data=data))
    monkeypatch.setattr(app.assistant.intents[MESSAGE_V1].model, "ask", ask)
    monkeypatch.setattr(app.runner, "_sleep", lambda seconds: None)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: addresses)
    monkeypatch.setattr(socket.socket, "connect", connect)
    app.runner.turn()
    assert alive == [True] * 4


def test_given_longer_timeouts_then_a_slow_try_is_still_not_a_hang():
    """Risk: the owner raises a timeout, and a slow model call then counts as a hang."""
    assert build(Config.from_env(env())).health.max_silence == 130  # 2 * (20 + 30) + 30
    assert build(Config.from_env(env(VOICE_LLM_TIMEOUT_SECONDS="100"))).health.max_silence == 290


@pytest.mark.parametrize("port", ["http", "-1", "65536"])
def test_given_a_bad_port_then_the_start_refuses_and_names_the_setting(port):
    with pytest.raises(ValueError, match="HEALTH_PORT"):
        Config.from_env(env(HEALTH_PORT=port))


def test_given_the_port_is_taken_then_the_start_refuses_and_names_the_setting(monkeypatch, capsys):
    """Risk: a second Assistant starts next to the first, or a raw traceback hides why the start failed."""
    import assistant.main as main_module

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        config = Config.from_env(env(HEALTH_PORT=str(taken.getsockname()[1])))
        monkeypatch.setattr(main_module, "load_dotenv", lambda *a, **k: None)
        monkeypatch.setattr(main_module, "setup_logging", lambda *a, **k: None)
        monkeypatch.setattr(main_module.Config, "from_env", classmethod(lambda cls: config))
        with pytest.raises(SystemExit) as e:
            main_module.main()
    assert e.value.code == 2 and "HEALTH_PORT" in capsys.readouterr().err


def test_given_the_order_api_is_down_when_the_process_starts_then_the_log_and_readyz_say_so(outside, tmp_path):
    """The whole process, as `start.sh` runs it. Risk: each part works, but `main` or `build` does not connect it, so
    nothing is checked at the start, or nothing answers the monitor (8.1, 8.7-8.10)."""
    outside.answers[ORDERS] = 503
    p = subprocess.Popen(
        [sys.executable, "-m", "assistant.main"],
        stderr=subprocess.PIPE,
        text=True,
        cwd=tmp_path,  # no .env here
        env={"PATH": "/usr/bin:/bin"} | env(SUPABASE_URL=outside.url, OLLAMA_URL=outside.url, HEALTH_PORT="0"),
    )
    end = threading.Timer(30, p.kill)  # a process that says nothing fails the test and does not hang it
    end.start()
    try:
        assert p.stderr is not None
        listening = next((line for line in p.stderr if "health_listening" in line), "")
        assert listening, "no health check"
        url = listening.split("url=")[1].split()[0]
        live, ready = (requests.get(f"{url}{path}", timeout=15) for path in ("/livez", "/readyz"))
        log = []
        for line in p.stderr:  # up to the last check
            log.append(line.split(" assistant ", 1)[-1].strip())
            if f"name={MODEL}" in line:
                break
        p.send_signal(signal.SIGTERM)
        p.stderr.read()
        assert p.wait(10) == 0
    finally:
        end.cancel()
        p.kill()
        p.stderr.close()
    assert live.status_code == 200 and ready.status_code == 503
    checks = ready.json()["checks"]
    assert checks["order_api"] == [{"status": "fail", "output": "HTTP 503"}]
    assert checks["event_queue"] == checks[MODEL] == [{"status": "pass"}]
    assert log == [
        "dependency name=event_queue status=ok",
        "dependency name=order_api status=failed error=HTTP 503",
        f"dependency name={MODEL} status=ok",
    ]

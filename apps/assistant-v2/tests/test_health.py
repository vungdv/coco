"""Liveness and readiness (ADR-0033; preorder 8.8 to 8.10), asked over HTTP as a monitor does, on any free port."""

import json
import socket
import struct
import threading
from typing import Any

import httpx2
import pytest

from assistant import cli, worker
from assistant.backoff import LONGEST_SECONDS
from assistant.dependencies import Dependencies
from assistant.failures import Unavailable
from assistant.health import Health, HealthServer
from assistant.progress import Progress
from assistant.telemetry.log import start_log
from assistant.voice import COMMAND_V1
from tests.fake_order_book import FakeOrderBook
from tests.test_dependencies import System, fails
from tests.test_worker import COMMAND, SPOKEN, FakeHandler, FakeQueue, StopWhenIdle, model_down, model_says

LONGEST = 150.0


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


class Rig:
    """A loop that runs or not, and the systems it depends on, behind the real server."""

    def __init__(self, **systems: System) -> None:
        self.clock = Clock()
        self.progress = Progress(clock=self.clock)
        self.stop = threading.Event()
        checked = Dependencies(systems or {"order_book": System()})
        self.health = Health(self.progress, checked, longest_step=LONGEST)

    def get(self, path: str, method: str = "GET") -> httpx2.Response:
        with HealthServer(self.health, 0) as server:
            return httpx2.request(method, f"http://127.0.0.1:{server.port}{path}")

    def running(self) -> Any:
        return self.progress.running(self.stop)


def loop_check(answer: httpx2.Response) -> dict[str, str]:
    [check] = answer.json()["checks"]["loop"]
    return check


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_working_assistant_is_alive_and_ready() -> None:
    """Given a loop that runs and systems that answer, when a monitor asks, then both answers are 200 in the form
    monitors read, and are never cached: protects against a monitor that raises a false alarm or reads an old answer."""
    rig = Rig(event_queue=System(), order_book=System(), model=System())

    with rig.running():
        live, ready = rig.get("/livez"), rig.get("/readyz")

    assert (live.status_code, live.json()) == (200, {"status": "pass", "checks": {"loop": [{"status": "pass"}]}})
    assert (ready.status_code, list(ready.json()["checks"])) == (200, ["loop", "event_queue", "order_book", "model"])
    assert ready.headers["content-type"] == "application/health+json"
    assert ready.headers["cache-control"] == "no-store"


# --- error conditions -------------------------------------------------------------------------------------------------


def test_a_system_that_is_down_makes_it_not_ready_but_still_alive() -> None:
    """Given an order book that is down, when a monitor asks, then the Assistant is not ready, the answer names the
    order book, and it is still alive (8.9, 8.10): protects against a supervisor that restarts it again and again in
    an outage that no restart ends."""
    rig = Rig(order_book=fails(Unavailable("order book: HTTP 503")), model=System())

    with rig.running():
        live, ready = rig.get("/livez"), rig.get("/readyz")

    assert live.status_code == 200
    assert (ready.status_code, ready.json()["status"]) == (503, "fail")
    assert ready.json()["checks"]["order_book"] == [{"status": "fail", "output": "order book: HTTP 503"}]
    assert ready.json()["checks"]["model"] == [{"status": "pass"}]


def test_a_loop_that_hangs_is_neither_alive_nor_ready() -> None:
    """Given a loop with no step for longer than the longest one, when a monitor asks, then both answers are 503 and
    say for how long (8.8): protects the shop from an Assistant that looks well and takes no order."""
    rig = Rig()

    with rig.running():
        rig.clock.now = LONGEST
        assert rig.get("/livez").status_code == 200
        rig.clock.now = LONGEST + 1
        live, ready = rig.get("/livez"), rig.get("/readyz")

    assert (live.status_code, ready.status_code) == (503, 503)
    assert loop_check(live) == {"status": "fail", "output": "no progress for 151 s"}


def test_a_loop_that_ended_with_an_error_is_not_ready_at_once_and_then_not_alive() -> None:
    """Given a loop on a thread that dies of an error while the server still answers, when a monitor asks, then the
    Assistant is not ready at once, and not alive once the longest step is over: protects against a process that is
    up and takes no events."""
    rig = Rig()

    def loop() -> None:
        try:
            with rig.running():
                raise RuntimeError("the loop broke")
        except RuntimeError:
            pass

    thread = threading.Thread(target=loop)
    thread.start()
    thread.join()

    ready = rig.get("/readyz")
    assert (ready.status_code, loop_check(ready)["output"]) == (503, "not taking events")
    rig.clock.now = LONGEST + 1
    assert rig.get("/livez").status_code == 503


def test_a_loop_that_starts_or_stops_is_alive_and_not_ready() -> None:
    """Given a loop that has not started, or was asked to stop, when a monitor asks, then it is alive and not ready:
    protects a start with slow checks from a restart."""
    rig = Rig()
    assert rig.get("/livez").status_code == 200
    assert rig.get("/readyz").status_code == 503

    with rig.running():
        rig.stop.set()
        assert rig.get("/livez").status_code == 200
        assert loop_check(rig.get("/readyz"))["output"] == "not taking events"


def test_a_check_that_hangs_does_not_hold_up_livez() -> None:
    """Given a check that hangs while `/readyz` waits for it, when a monitor asks `/livez`, then it answers at once:
    protects against an outage that looks like a hang, and so ends in a restart."""
    asked, release = threading.Event(), threading.Event()

    def hang() -> None:
        asked.set()
        release.wait(10)

    rig = Rig(order_book=System(hang))
    with rig.running(), HealthServer(rig.health, 0) as server:
        url = f"http://127.0.0.1:{server.port}"
        ready = threading.Thread(target=httpx2.get, args=(f"{url}/readyz",), kwargs={"timeout": 15})
        ready.start()
        assert asked.wait(5)
        assert httpx2.get(f"{url}/livez", timeout=2).status_code == 200
        release.set()
        ready.join()


def test_a_bug_in_a_check_is_logged_by_its_type_only(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a check of the loop that fails with an error that quotes a key, when a monitor asks, then the log has one
    line with the error's type, and stderr has no traceback: protects the key (Q-SEC-4)."""
    start_log()
    rig = Rig()

    def bug() -> float:
        raise ValueError("secret-key")

    rig.progress.silent_seconds = bug  # type: ignore[method-assign]
    with pytest.raises(httpx2.TransportError):
        rig.get("/livez")

    out, err = capsys.readouterr()
    failed = [line for line in map(json.loads, out.splitlines()) if line["event"] == "health_request_failed"]
    assert [line["error"] for line in failed] == ["ValueError"]
    assert "secret-key" not in out and err == ""


def test_a_monitor_that_gave_up_is_no_error(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a monitor that resets its connection before the answer, when the answer is sent, then nothing is printed:
    protects the log from a traceback for each probe during an outage."""
    start_log()
    asked, release, answered = threading.Event(), threading.Event(), threading.Event()

    def slow() -> None:
        asked.set()
        release.wait(10)

    rig = Rig(order_book=System(slow))
    with HealthServer(rig.health, 0) as server:
        handled = server._server.shutdown_request

        def done(request: Any) -> None:
            handled(request)
            answered.set()

        server._server.shutdown_request = done  # type: ignore[method-assign]
        with socket.create_connection(("127.0.0.1", server.port)) as monitor:
            monitor.sendall(b"GET /readyz HTTP/1.0\r\n\r\n")
            assert asked.wait(5)
            monitor.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close at once
        release.set()
        assert answered.wait(5)

    out, err = capsys.readouterr()
    assert "health_request_failed" not in out and err == ""


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_the_rules_of_http_hold() -> None:
    """Given a HEAD request, or a path that is not there, when it is asked, then the answer has no body, or is a 404
    problem (RFC 9457): protects a monitor that asks with HEAD, and one with a mistyped path from a false "well"."""
    rig = Rig()

    head, unknown = rig.get("/livez", "HEAD"), rig.get("/health")

    assert (head.status_code, head.content) == (200, b"")
    assert (unknown.status_code, unknown.headers["content-type"]) == (404, "application/problem+json")


# --- the loop's side --------------------------------------------------------------------------------------------------


class SlowStop(StopWhenIdle):
    """Each wait takes its time on the clock, and says how long the loop was then silent."""

    def __init__(self, clock: Clock, progress: Progress) -> None:
        super().__init__()
        self.silences: list[float] = []
        self._clock, self._progress = clock, progress

    def wait(self, timeout: float | None = None) -> bool:
        self._clock.now += timeout or 0
        self.silences.append(self._progress.silent_seconds())
        return super().wait(timeout)


def test_the_loop_is_not_silent_during_an_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given a model that is down for hours and waits as long as they get, when the worker runs, then the loop is never
    silent for longer than one wait, which is within the limit (8.9): protects against a restart during an outage."""
    monkeypatch.setattr("random.uniform", lambda low, high: high)
    clock = Clock()
    progress = Progress(clock=clock)
    stop = SlowStop(clock, progress)
    model = model_down(Unavailable("model: no connection", "model.no_connection"), times=100)

    worker.run(FakeQueue(SPOKEN), model, FakeOrderBook(), {COMMAND_V1: FakeHandler()}, stop, progress=progress)

    assert clock.now > 3600
    assert max(stop.silences) == LONGEST_SECONDS < cli.LONGEST_STEP_SECONDS


def test_slow_steps_do_not_add_up_to_a_hang() -> None:
    """Given a take, a handling and an ack that each take 100 s, when the worker runs, then the loop is never silent
    for longer than one of them: protects against a restart in the middle of an order, because the loop notes its
    steps too seldom."""
    clock = Clock()
    progress = Progress(clock=clock)
    silences: list[float] = []

    def slow() -> None:
        clock.now += 100
        silences.append(progress.silent_seconds())

    class SlowQueue(FakeQueue):
        def _call(self, name: str) -> None:
            slow()
            super()._call(name)

    handlers = {COMMAND_V1: FakeHandler(during=slow)}

    worker.run(SlowQueue(SPOKEN), model_says(COMMAND), FakeOrderBook(), handlers, StopWhenIdle(), progress=progress)

    assert silences == [100, 100, 100]

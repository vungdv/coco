"""The whole command as its own process, against a stand-in for Supabase and Ollama on a real port: what the start says
(preorder 8.1, 8.7, 9.11; voice-commands 9.8), and what it answers a monitor (8.8 to 8.10)."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx2
import pytest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest

from tests.fake_event_queue import API_KEY
from tests.outside import Outside, outside

COMMAND = "from assistant.cli import main; main()"
MODEL = "qwen-test:7b"


class Running:
    """The command while it runs, and the log lines it wrote so far."""

    def __init__(self, process: "subprocess.Popen[str]") -> None:
        self.process = process
        self.text = ""

    def until(self, event: str) -> list[dict[str, Any]]:
        """The lines up to the first of this event, which is the last one."""
        assert self.process.stdout is not None
        lines = []
        for line in self.process.stdout:
            self.text += line
            lines.append(json.loads(line))
            if lines[-1]["event"] == event:
                return lines
        raise AssertionError(f"the command ended without {event}")


@contextmanager
def command(world: Outside, **settings: str) -> Iterator[Running]:
    env = {
        "PATH": os.environ["PATH"],
        "OTEL_SDK_DISABLED": "true",
        "SUPABASE_URL": world.url,
        "SUPABASE_API_KEY": API_KEY,
        "OLLAMA_URL": world.url,
        "OLLAMA_MODEL": MODEL,
        "HEALTH_PORT": "0",  # any free one
    } | settings
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", COMMAND], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
    )
    end = threading.Timer(30, process.kill)  # a command that says nothing fails the test and does not hang it
    end.start()
    try:
        yield Running(process)
    finally:
        end.cancel()
        process.kill()
        process.communicate()


@pytest.fixture
def world() -> Iterator[Outside]:
    with outside() as state:
        yield state


def without_time(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in line.items() if k != "time"} for line in lines]


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_the_start_says_what_it_runs_with_and_what_answers(world: Outside) -> None:
    """Given everything up, when the command starts, then the log names the order service, the limits, the provider and
    model of each kind of input, and each system that answers, before the first event is asked for; and it holds no
    key, and no address of the model: protects the owner from a run on the wrong project or model, and the key from
    the log."""
    with command(world) as running:
        lines = without_time(running.until("no_event"))
        running.process.send_signal(signal.SIGTERM)
        assert running.process.wait(20) == 128 + signal.SIGTERM

    listening = lines.pop(0)
    assert listening["event"] == "health_listening" and listening["url"].startswith("http://127.0.0.1:")
    model = {"intent_version": 1, "provider": "ollama", "model": MODEL}
    assert lines == [
        {
            "level": "INFO",
            "event": "wired",
            "supabase": world.url.removeprefix("http://"),
            "limits": {
                "supabase_call_seconds": 10.0,
                "model_seconds": 60.0,
                "longest_wait_seconds": 60.0,
                "days_ahead": 31,
                "quantity": 99,
            },
        },
        {"level": "INFO", "event": "intent_wired", "intent": "preorder", **model},
        {"level": "INFO", "event": "intent_wired", "intent": "voice", **model},
        {"level": "INFO", "event": "dependency_checked", "dependency": "event_queue", "available": True},
        {"level": "INFO", "event": "dependency_checked", "dependency": "order_book", "available": True},
        {"level": "INFO", "event": "dependency_checked", "dependency": "model", "available": True},
        {"level": "INFO", "event": "no_event"},
    ]
    assert API_KEY not in running.text


# --- error conditions -------------------------------------------------------------------------------------------------


def test_a_system_that_is_down_is_an_error_in_the_log_and_the_run_starts(world: Outside) -> None:
    """Given a model that is missing and an order book that is down, when the command starts, then each is an error
    that says why, and events are taken all the same (preorder 8.7): protects against an outage that stops the start,
    and against one that nobody is told of."""
    world.statuses = {"/functions/v1/orders": 503, "/api/show": 404}

    with command(world) as running:
        lines = running.until("no_event")

    checked = {line["dependency"]: line for line in lines if line["event"] == "dependency_checked"}
    assert checked["event_queue"]["available"] is True
    assert (checked["order_book"]["level"], checked["order_book"]["reason"]) == ("ERROR", "order book: HTTP 503")
    assert (checked["model"]["level"], checked["model"]["reason"]) == ("ERROR", "model: not found")


def test_an_address_with_a_password_is_logged_without_it(world: Outside) -> None:
    """Given a Supabase address that holds a user and a password, when the command starts, then only its host is
    logged: protects a secret that was put in the address."""
    host = world.url.removeprefix("http://")

    with command(world, SUPABASE_URL=f"http://user:hidden@{host}") as running:
        lines = running.until("no_event")

    assert next(line for line in lines if line["event"] == "wired")["supabase"] == host
    assert "hidden" not in running.text


# --- the health check -------------------------------------------------------------------------------------------------


def test_a_monitor_is_told_which_system_is_down_and_that_the_assistant_is_alive(world: Outside) -> None:
    """Given an order book that is down, when a monitor asks the running command, then it is alive, and it is not ready
    because of the order book only; no key and no address is in the answer: protects against parts that each work and
    that the command does not connect, and against a restart that ends no outage (preorder 8.8 to 8.10)."""
    world.statuses = {"/functions/v1/orders": 503}

    with command(world) as running:
        url = next(line["url"] for line in running.until("no_event") if line["event"] == "health_listening")
        live, ready = httpx2.get(f"{url}/livez"), httpx2.get(f"{url}/readyz", timeout=15)

    assert (live.status_code, live.json()["status"]) == (200, "pass")
    assert ready.status_code == 503
    assert ready.json() == {
        "status": "fail",
        "checks": {
            "loop": [{"status": "pass"}],
            "event_queue": [{"status": "pass"}],
            "order_book": [{"status": "fail", "output": "order book: HTTP 503"}],
            "model": [{"status": "pass"}],
        },
    }
    assert API_KEY not in ready.text and world.url not in ready.text


def test_a_second_assistant_on_the_same_port_does_not_start(world: Outside) -> None:
    """Given one Assistant running, when a second one starts with the same port, then it ends before it takes an event
    and names the setting: protects the shop from two Assistants that share the inboxes."""
    with command(world) as first:
        url = next(line["url"] for line in first.until("no_event") if line["event"] == "health_listening")
        port = url.rsplit(":", 1)[1]
        with command(world, HEALTH_PORT=port) as second:
            _, err = second.process.communicate(timeout=20)

    assert second.process.returncode == 1
    assert f"HEALTH_PORT {port}: " in err and "another Assistant" in err


@pytest.mark.parametrize("port", ["http", "-1", "65536"])
def test_a_bad_port_stops_the_command_and_names_the_setting(world: Outside, port: str) -> None:
    """Given a port that is none, when the command starts, then it ends and names the setting: protects the owner from
    a traceback that does not say what to correct."""
    with command(world, HEALTH_PORT=port) as running:
        _, err = running.process.communicate(timeout=20)

    assert running.process.returncode == 1
    assert "HEALTH_PORT must be a port number" in err


# --- the numbers ------------------------------------------------------------------------------------------------------


def test_the_running_command_sends_whether_the_order_book_and_the_model_answer(world: Outside) -> None:
    """Given an order book that is down, when the command runs and is stopped, then the collector is told so, and that
    the model answers, with no reason, key or address of a system; and the stop does not change it (monitoring 1.1,
    5.1): protects against a check that the command never connects to the numbers, and against a stop that looks like
    an outage."""
    world.statuses = {"/functions/v1/orders": 503}
    sending = {"OTEL_SDK_DISABLED": "false", "OTEL_EXPORTER_OTLP_ENDPOINT": world.url}

    with command(world, OTEL_METRIC_EXPORT_INTERVAL="100", **sending) as running:
        running.until("no_event")
        end = time.monotonic() + 10
        while b"bep.dependency.available" not in world.numbers and time.monotonic() < end:
            time.sleep(0.05)
        running.process.send_signal(signal.SIGTERM)
        assert running.process.wait(20) == 128 + signal.SIGTERM

    request = ExportMetricsServiceRequest.FromString(world.numbers)
    metrics = [m for r in request.resource_metrics for s in r.scope_metrics for m in s.metrics]
    points = [p for m in metrics if m.name == "bep.dependency.available" for p in m.gauge.data_points]
    assert {(p.attributes[0].value.string_value, p.as_int) for p in points} == {("order_book", 0), ("model", 1)}
    assert {tuple(a.key for a in p.attributes) for p in points} == {("dependency",)}
    for secret in (API_KEY, "HTTP 503", MODEL):
        assert secret.encode() not in world.numbers
    assert world.url not in str(points)

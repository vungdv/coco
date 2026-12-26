"""The whole command as its own process, against a stand-in for Supabase and Ollama on a real port: what the start says
(preorder 8.1, 8.7, 9.11; voice-commands 9.8)."""

import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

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
    } | settings
    process = subprocess.Popen([sys.executable, "-u", "-c", COMMAND], stdout=subprocess.PIPE, text=True, env=env)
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
        {"level": "INFO", "event": "intent_wired", "intent": "zalo", **model},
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

    assert lines[0]["supabase"] == host
    assert "hidden" not in running.text

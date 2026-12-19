"""The checks at the start (ADR-0032, preorder 8.1) against a mock HTTP server that stands for Supabase and Ollama."""

from __future__ import annotations

import logging
import socket
import threading
import time

import pytest
import requests

from assistant.config import Config
from assistant.dependencies import check_dependencies, log_dependencies
from assistant.shared.model_adapter import ModelSettings, check_model
from tests.config_env import CLOUDFLARE_ENV, env
from tests.outside import DEPTH, MODEL, ORDERS, SHOW


def test_given_all_answer_when_checked_then_each_is_ok_and_nothing_is_written(outside, caplog):
    """Risk: the check itself writes an order or takes an event, or asks the one shared model twice."""
    with caplog.at_level(logging.INFO):
        log_dependencies(outside.config())
    assert [r.getMessage() for r in caplog.records if r.name == "assistant"] == [
        "dependency name=event_queue status=ok",
        "dependency name=order_api status=ok",
        f"dependency name={MODEL} status=ok",
    ]
    assert sorted(outside.calls) == [("GET", DEPTH), ("GET", ORDERS), ("POST", SHOW)]  # asked at the same time


@pytest.mark.parametrize(
    ("path", "status", "name", "problem"),
    [
        (DEPTH, 401, "event_queue", "event queue depth: HTTP 401"),  # the key is wrong or revoked
        (DEPTH, 503, "event_queue", "event queue depth: HTTP 503"),
        (ORDERS, 404, "order_api", "HTTP 404"),  # the function is not deployed
        (SHOW, 404, MODEL, "model missing"),
        (SHOW, 500, MODEL, "HTTP 500"),
    ],
)
def test_given_one_fails_when_checked_then_only_that_one_is_an_error(outside, caplog, path, status, name, problem):
    outside.answers[path] = status
    log_dependencies(outside.config())
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert errors == [f"dependency name={name} status=failed error={problem}"]


@pytest.mark.parametrize("body", [b"<html>Wi-Fi login</html>", b"{}", b"[]"])
def test_given_another_server_answers_for_the_queue_then_it_is_a_failure_and_not_a_crash(outside, body):
    """Risk: a Wi-Fi login page answers 200, and reading it ends the Assistant."""
    outside.body = body
    assert check_dependencies(outside.config())["event_queue"] == "not an Event Queue API answer"


def test_given_nothing_answers_when_checked_then_it_is_logged_and_the_start_goes_on(caplog):
    """Risk: an outage at the start ends the Assistant instead of being waited out (ADR-0031)."""
    config = Config.from_env(env(OLLAMA_URL="http://127.0.0.1:9"))
    log_dependencies(config)
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 3 and all("ConnectionError" in e for e in errors)
    assert config.publisher.api_key not in caplog.text


def test_given_an_error_no_check_expects_then_it_is_that_checks_failure_and_the_start_goes_on(outside, caplog):
    """Risk: a token pasted with curly quotes, which no HTTP header can carry, ends the start with a traceback, and
    `/readyz` then sends no answer. The message holds the token, so only the class is logged."""
    token = "\u201ccf-TOKEN-1234\u201d"
    log_dependencies(outside.config(**CLOUDFLARE_ENV | {"CLOUDFLARE_API_TOKEN": token}))  # voice stays on Ollama
    assert [r.getMessage() for r in caplog.records if r.levelname == "ERROR"] == [
        "dependency name=model:cloudflare/@cf/meta/llama-3.3-70b-instruct-fp8-fast status=failed"
        " error=UnicodeEncodeError"
    ]
    assert len(outside.calls) == 3 and "cf-TOKEN" not in caplog.text


def test_given_an_api_key_no_header_can_carry_then_the_queue_is_not_said_to_answer_wrongly(outside):
    """Risk: nothing was sent, but the log says that something else answers at the address, so the owner looks at the
    network and not at the key."""
    found = check_dependencies(outside.config(SUPABASE_API_KEY="\u201cbpb-key\u201d"))
    assert found == {"event_queue": "UnicodeEncodeError", "order_api": None, MODEL: None}


def test_given_a_check_that_outlives_its_own_timeout_then_the_round_still_ends_in_time(outside, monkeypatch):
    """Risk: a slow name lookup, or a host with several silent addresses, holds `/readyz` longer than a monitor waits,
    so the owner reads "it is not running" instead of what fails."""
    lookup, release = socket.getaddrinfo, threading.Event()

    def slow_lookup(host, *args, **kwargs):
        if host == "shop.example":
            release.wait(5)
        return lookup("127.0.0.1" if host == "shop.example" else host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", slow_lookup)
    monkeypatch.setattr("assistant.dependencies.ROUND_SECONDS", 0.5)
    config = outside.config(SUPABASE_URL=outside.url.replace("127.0.0.1", "shop.example"))
    started = time.monotonic()
    found = check_dependencies(config)
    took = time.monotonic() - started
    release.set()
    assert took < 2
    assert found == {"event_queue": "no result within 0.5s", "order_api": "no result within 0.5s", MODEL: None}


def test_given_each_intent_has_its_own_model_then_both_are_checked(outside):
    found = check_dependencies(outside.config(VOICE_OLLAMA_MODEL="qwen3:4b"))
    assert list(found) == ["event_queue", "order_api", "model:ollama/qwen3:4b", MODEL]


@pytest.mark.parametrize(("status", "problem"), [(200, None), (401, "HTTP 401"), (404, "HTTP 404")])
def test_given_a_hosted_model_then_the_token_is_checked_and_no_secret_is_in_the_answer(monkeypatch, status, problem):
    sent = {}

    def get(url, **kwargs):
        sent.update(kwargs, url=url)
        r = requests.Response()
        r.status_code = status
        return r

    monkeypatch.setattr(requests, "get", get)
    account, token = CLOUDFLARE_ENV["CLOUDFLARE_ACCOUNT_ID"], CLOUDFLARE_ENV["CLOUDFLARE_API_TOKEN"]
    settings = ModelSettings("cloudflare", "@cf/m", 20, cloudflare_account_id=account, cloudflare_api_token=token)
    assert check_model(settings, 1) == problem
    assert f"/accounts/{account}/ai/" in sent["url"] and sent["headers"] == {"Authorization": f"Bearer {token}"}

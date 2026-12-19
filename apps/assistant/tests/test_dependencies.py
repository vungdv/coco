"""The checks at the start (ADR-0032, preorder 8.1) against a mock HTTP server that stands for Supabase and Ollama."""

from __future__ import annotations

import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from assistant.config import Config
from assistant.dependencies import check_dependencies, log_dependencies
from assistant.shared.model_adapter import ModelSettings, check_model
from tests.config_env import CLOUDFLARE_ENV, env

DEPTH, ORDERS, SHOW = "/functions/v1/event-queue/depth", "/functions/v1/orders", "/api/show"
MODEL = "model:ollama/qwen2.5:7b-instruct"


class Outside:
    """Supabase and Ollama on one port. `answers` is the status of each path, all healthy at first."""

    def __init__(self) -> None:
        self.answers = {DEPTH: 200, ORDERS: 405, SHOW: 200}
        self.body = b'{"depth": 0}'
        self.calls: list[tuple[str, str]] = []
        outside = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self):
                self.rfile.read(int(self.headers.get("content-length") or 0))
                path = self.path.split("?")[0]
                outside.calls.append((self.command, path))
                body = outside.body
                self.send_response(outside.answers[path])
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def config(self, **extra: str) -> Config:
        return Config.from_env(env(SUPABASE_URL=self.url, OLLAMA_URL=self.url, **extra))


@pytest.fixture
def outside():
    o = Outside()
    yield o
    o.server.shutdown()
    o.server.server_close()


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

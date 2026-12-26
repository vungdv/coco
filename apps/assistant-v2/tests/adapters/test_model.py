"""What one call to the local model raises for each way its server can fail, over a real socket, so that the library's
own translation is part of the test."""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelHTTPError, ModelRequestTimeout, UnexpectedModelBehavior

from assistant.adapters.model import ollama_model
from assistant.failures import InvalidEvent, Unavailable

WORDS = "mai cho chị 2 phần"
ANSWER = {
    "id": "1",
    "object": "chat.completion",
    "created": 1,
    "model": "m",
    "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
}


class Server:
    """Answers every request in one way, and counts them."""

    def __init__(self) -> None:
        self.status = 200
        self.body: object = ANSWER
        self.seconds = 0.0  # how long each answer takes
        self.requests = 0
        self.url = ""


@contextmanager
def serving() -> Iterator[Server]:
    state = Server()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            state.requests += 1
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(state.seconds)
            body = json.dumps(state.body).encode()
            try:
                self.send_response(state.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass  # the client did not wait

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}/"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def server() -> Iterator[Server]:
    with serving() as state:
        yield state


def ask(url: str, *, timeout: float = 5.0) -> str:
    agent = Agent(ollama_model(url, "m", timeout=timeout), retries=0)
    return agent.run_sync(WORDS, model_settings={"temperature": 0}).output


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_the_model_answers(server: Server) -> None:
    """Given a model that works, when it is asked, then its answer comes back after one request: protects against a
    translation that changes a good answer."""
    assert ask(server.url) == "ok"
    assert server.requests == 1


# --- error conditions -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (401, "model.key_refused"),
        (403, "model.key_refused"),
        (404, "model.not_found"),
        (429, "model.rate_limit"),
        (502, "model.http_502"),
        (503, "model.http_503"),
        (504, "model.http_504"),
    ],
)
def test_a_model_that_is_down_or_refuses_the_settings_is_unavailable(
    server: Server, status: int, error_type: str
) -> None:
    """Given a server that is down, rate limits, refuses the key or does not have the model, when it is asked, then it
    is Unavailable after one request, and the reason does not quote the server (preorder 9.7): protects a good order
    from being blamed for an outage, the server from the library's own retries, and the log from a customer's words."""
    server.status, server.body = status, {"error": {"message": WORDS}}

    with pytest.raises(Unavailable) as raised:
        ask(server.url)

    assert raised.value.reason.startswith("model: ") and WORDS not in raised.value.reason
    assert raised.value.error_type == error_type  # what monitoring counts the failed try under (monitoring 3.2)
    assert server.requests == 1


def test_a_model_that_cannot_be_reached_is_unavailable() -> None:
    """Given no server at the address, as when Ollama is stopped, when the model is asked, then it is Unavailable
    (preorder 9.7): protects against the outage the shop sees most."""
    with serving() as gone:
        url = gone.url

    with pytest.raises(Unavailable, match="^model: no connection$") as raised:
        ask(url)
    assert raised.value.error_type == "model.no_connection"


def test_an_event_too_long_for_the_model_is_invalid(server: Server) -> None:
    """Given a server that says the prompt is too long, when it is asked, then the event is invalid: protects against
    waiting for a service that is not down."""
    server.status, server.body = 400, {"error": {"message": WORDS, "code": "context_length_exceeded"}}

    with pytest.raises(InvalidEvent, match="^model: the event is too long$"):
        ask(server.url)


def test_a_server_error_is_not_translated(server: Server) -> None:
    """Given a server that answers 500, when it is asked, then the library's error comes through after one request: it
    does not say whose fault it is, so the try will count (preorder 9.8)."""
    server.status, server.body = 500, {"error": {"message": WORDS}}

    with pytest.raises(ModelHTTPError):
        ask(server.url)
    assert server.requests == 1


def test_a_model_that_is_too_slow_is_cut_off_and_not_translated(server: Server) -> None:
    """Given a model slower than the time limit, when it is asked, then the call ends at the limit with an error that is
    not Unavailable (order-intake 4.2, preorder 9.8): protects the queue's lease, and the events behind, from one event
    the model never finishes."""
    server.seconds = 1.0

    with pytest.raises(ModelRequestTimeout):
        ask(server.url, timeout=0.1)


def test_an_answer_that_cannot_be_read_stays_no_usable_answer(server: Server) -> None:
    """Given a server that answers with no choices, when it is asked, then it is still the error that the worker and
    the evals count as no usable answer (preorder 9.9): protects against trying the same answer without end."""
    server.body = ANSWER | {"choices": []}

    with pytest.raises(UnexpectedModelBehavior):
        ask(server.url)

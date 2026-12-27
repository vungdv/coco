"""The command that asks the real model, against a server that answers as Ollama does."""

import json
import sys
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

import evals.__main__ as command
from evals.cases import Cases, load

ANSWER = '{"result": {"kind": "ignore_message", "data": {"reason": "chat"}}}'


class FakeOllama(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keeps the connection open between requests, as Ollama does

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        message = {"role": "assistant", "content": ANSWER}
        body = json.dumps(
            {
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 0,
                "model": "fake",
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def ollama() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    server.daemon_threads = True
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_two_sets_run_in_one_command(
    ollama: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given two sets, when one command runs both, then each gets its report: protects the second set from the first
    one's connection, which belongs to an event loop that has ended."""

    def two_cases(name: str) -> Cases:
        cases = load(name)
        cases.cases = cases.cases[:2]
        return cases

    monkeypatch.setenv("OLLAMA_URL", ollama)
    monkeypatch.setattr(command, "load", two_cases)
    monkeypatch.setattr(command, "release", lambda *args: True)
    monkeypatch.setattr(sys, "argv", ["evals", "zalo-messages", "zalo-held-out"])

    command.main()

    printed = capsys.readouterr().out
    assert "## zalo-messages: 2 cases" in printed and "## zalo-held-out: 2 cases" in printed

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from assistant.telemetry import telemetry

_received: dict[str, bytes] = {}


@pytest.fixture(scope="session", autouse=True)
def _stand_in_collector() -> Iterator[None]:
    """A stand-in for the OpenTelemetry Collector, for the whole session: the SDK is set up once in a process, with the
    address it finds first. No test sends to a real collector."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            _received[self.path] = _received.get(self.path, b"") + body
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    with pytest.MonkeyPatch.context() as env:
        env.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
        # First, as when the assistant starts: the evals' command sets a global provider of its own, and only the first
        # one set counts. In use, each command is a process of its own.
        with telemetry():
            pass
        yield
    # The server stays up: the SDK sends what is left when the process exits, after the session ends.


@pytest.fixture
def collector() -> dict[str, bytes]:
    """What the collector received during the test, by path."""
    with telemetry():  # sends what earlier tests left waiting
        pass
    _received.clear()
    return _received

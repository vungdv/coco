"""Everything outside the Assistant's process, on one real port: the Event Queue API, the Order API, Ollama and the
OpenTelemetry Collector, for a test of the whole process."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx2

from tests.fake_event_queue import FakeEventQueueApi


class Outside:
    def __init__(self) -> None:
        self.queue = FakeEventQueueApi()
        self.statuses: dict[str, int] = {}  # what a path answers instead of 200
        self.numbers = b""  # what was sent to it as the OpenTelemetry Collector's metrics
        self.url = ""

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if status := self.statuses.get(path):
            return httpx2.Response(status, json={"title": "Error", "status": status})
        if path.startswith("/functions/v1/event-queue/"):
            with self.queue.client() as client:
                return client.send(request)
        if path == "/v1/metrics":
            self.numbers += request.content
            return httpx2.Response(200)
        if path == "/functions/v1/orders":
            return httpx2.Response(200, json={"orders": []})
        return httpx2.Response(200, json={})  # Ollama's /api/show


@contextmanager
def outside() -> Iterator[Outside]:
    state = Outside()

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            sent = httpx2.Request(self.command, state.url + self.path, headers=dict(self.headers), content=body)
            r = state.answer(sent)
            self.send_response(r.status_code)
            self.send_header("Content-Length", str(len(r.content)))
            self.end_headers()
            self.wfile.write(r.content)

        do_GET = do_POST = _answer

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()

"""Whether the Assistant is alive and ready, for a monitor or a supervisor, over HTTP (ADR-0033; preorder 8.8 to 8.10).

    GET /livez    alive: the loop goes on. If not, restart the Assistant.
    GET /readyz   ready: alive, taking events, and every system it depends on answers. If not, look; do not restart.

200 is yes and 503 is no. The body names each check, as `application/health+json`. An outage elsewhere never shows on
`/livez`, as a restart would not end it. No traffic is steered by `/readyz`: the loop waits an outage out by itself.

The server has its own threads, which only read. It listens on this computer only, and says nothing of an event."""

import json
import sys
import threading
from collections.abc import Callable, Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self

from assistant.dependencies import Dependencies, Results
from assistant.progress import Progress
from assistant.telemetry import health_log

HOST = "127.0.0.1"


class Health:
    def __init__(self, progress: Progress, dependencies: Dependencies, *, longest_step: float) -> None:
        """`longest_step`: a loop with no sign of life for more seconds than this hangs."""
        self._progress, self._dependencies, self._longest_step = progress, dependencies, longest_step

    def live(self) -> Results:
        silent = self._progress.silent_seconds()
        return {"loop": f"no progress for {silent:.0f} s" if silent > self._longest_step else None}

    def ready(self) -> Results:
        loop = self.live()["loop"] or (None if self._progress.taking_events else "not taking events")
        return {"loop": loop, **self._dependencies.results()}


class HealthServer:
    """Answers while the `with` block runs. Raises OSError when the port is taken; port 0 takes a free one."""

    def __init__(self, health: Health, port: int) -> None:
        routes = {"/livez": health.live, "/readyz": health.ready}

        class Handler(_Handler):
            checks = routes

        self._server = _Server((HOST, port), Handler)
        self.port: int = self._server.server_port

    def __enter__(self) -> Self:
        threading.Thread(target=self._server.serve_forever, name="health", daemon=True).start()
        health_log.health_listening(f"http://{HOST}:{self.port}")
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()


class _Server(ThreadingHTTPServer):
    allow_reuse_port = False  # a second Assistant on this computer must not start beside the first

    def handle_error(self, request: object, client_address: object) -> None:
        """To the log, by its type only, and not as a traceback on stderr. A monitor that gave up is no error."""
        error = sys.exception()
        if isinstance(error, Exception) and not isinstance(error, ConnectionError):
            health_log.health_request_failed(error)


class _Handler(BaseHTTPRequestHandler):
    checks: Mapping[str, Callable[[], Results]]
    timeout = 10  # seconds: a client that sends nothing does not hold a thread for ever

    def do_GET(self) -> None:
        check = self.checks.get(self.path.split("?")[0])
        if check is None:
            problem = {"type": "about:blank", "title": "Not Found", "status": 404}
            self._send(HTTPStatus.NOT_FOUND, "application/problem+json", problem)
            return
        found = check()
        ok = all(problem is None for problem in found.values())
        body = {"status": _word(ok), "checks": {name: [_result(problem)] for name, problem in found.items()}}
        self._send(HTTPStatus.OK if ok else HTTPStatus.SERVICE_UNAVAILABLE, "application/health+json", body)

    do_HEAD = do_GET

    def _send(self, status: HTTPStatus, content_type: str, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        """Nothing: a probe every few seconds would drown the log."""


def _word(ok: bool) -> str:
    return "pass" if ok else "fail"


def _result(problem: str | None) -> dict[str, str]:
    return {"status": _word(True)} if problem is None else {"status": _word(False), "output": problem}

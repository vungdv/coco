"""Whether the Assistant is alive and ready, for a monitor or a supervisor (ADR-0033).

    GET /livez    alive: its loop makes progress. If not, restart it.
    GET /readyz   ready: alive, taking events, and every system it depends on answers. If not, look; do not restart.

200 is yes and 503 is no. The body names each check, in the `application/health+json` form. An outage elsewhere never
shows on `/livez`, as a restart would not end it. A worker gets no traffic, so nothing is routed by `/readyz`: the
runner goes on by itself (ADR-0031).

The server has its own threads, which only read (ADR-0028: the events stay on the one main thread). It listens on this
computer only.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from collections.abc import Callable, Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Protocol

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
CACHE_SECONDS = 10.0  # a monitor that asks often does not load Supabase or the model provider

Checks = Mapping[str, str | None]  # each check by name, with what is wrong, or None


class Loop(Protocol):  # the runner
    @property
    def taking_events(self) -> bool: ...
    def silent_seconds(self) -> float: ...


class Health:
    def __init__(self, loop: Loop, dependencies: Callable[[], Checks], *, max_silence: float) -> None:
        """`max_silence`: a loop with no sign of life for longer than this hangs."""
        self._loop, self._dependencies, self.max_silence = loop, dependencies, max_silence
        self._lock = threading.Lock()  # probes at the same time share one round of checks
        self._cached: tuple[float, Checks] | None = None

    def live(self) -> Checks:
        silent = self._loop.silent_seconds()
        return {"runner": f"no progress for {silent:.0f}s" if silent > self.max_silence else None}

    def ready(self) -> Checks:
        runner = self.live()["runner"] or (None if self._loop.taking_events else "not taking events")
        return {"runner": runner, **self._answers()}

    def _answers(self) -> Checks:
        with self._lock:
            if self._cached is None or time.monotonic() - self._cached[0] > CACHE_SECONDS:
                found = self._dependencies()
                self._cached = (time.monotonic(), found)
            return self._cached[1]


class HealthServer:
    """Serves `health` while the `with` block runs. Raises OSError when the port is taken."""

    def __init__(self, health: Health, port: int) -> None:
        routes = {"/livez": health.live, "/readyz": health.ready}

        class Handler(_Handler):
            checks = routes

        self._server = _Server((HOST, port), Handler)
        self.port = self._server.server_port

    def __enter__(self) -> HealthServer:
        threading.Thread(target=self._server.serve_forever, name="health", daemon=True).start()
        log.info("health_listening url=http://%s:%d paths=/livez,/readyz", HOST, self.port)
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()


class _Server(ThreadingHTTPServer):
    def handle_error(self, request: object, client_address: object) -> None:
        """To the log, which removes secrets, and not straight to stderr. A monitor that gave up is no error."""
        if isinstance(sys.exception(), ConnectionError):
            log.debug("health_client_gone")
        else:
            log.exception("health_request_failed")


class _Handler(BaseHTTPRequestHandler):
    checks: Mapping[str, Callable[[], Checks]]
    timeout = 10  # a client that sends nothing does not hold a thread for ever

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

    def _send(self, status: HTTPStatus, content_type: str, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        log.debug("health_request " + format, *args)  # a probe every few seconds would drown the log


def _word(ok: bool) -> str:
    return "pass" if ok else "fail"


def _result(problem: str | None) -> dict[str, str]:
    return {"status": _word(True)} if problem is None else {"status": _word(False), "output": problem}

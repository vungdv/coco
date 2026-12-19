"""A mock HTTP server that stands for Supabase and Ollama."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from assistant.config import Config
from tests.config_env import env

QUEUE, ORDERS, SHOW = "/functions/v1/event-queue", "/functions/v1/orders", "/api/show"
DEPTH, CONSUME = f"{QUEUE}/depth", f"{QUEUE}/consume"
MODEL = "model:ollama/qwen2.5:7b-instruct"


class Outside:
    """Supabase and Ollama on one port. `answers` is the status of each path, all healthy at first."""

    def __init__(self) -> None:
        self.answers = {DEPTH: 200, CONSUME: 204, ORDERS: 405, SHOW: 200}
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
                status = outside.answers[path]
                body = b"" if status == 204 else outside.body
                self.send_response(status)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def config(self, **extra: str) -> Config:
        return Config.from_env(env(**{"SUPABASE_URL": self.url, "OLLAMA_URL": self.url} | extra))

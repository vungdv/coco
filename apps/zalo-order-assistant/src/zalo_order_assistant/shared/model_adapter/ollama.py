"""Local provider: Ollama on the shop's computer. Nothing leaves the machine (NFR-1)."""

from __future__ import annotations

import json

import requests

from zalo_order_assistant.shared.model_adapter.errors import ModelInvalid, ModelTimeout, ModelUnavailable


class OllamaChatModel:
    def __init__(self, model: str, url: str, timeout: float, session: requests.Session | None = None) -> None:
        self.model, self.url, self.timeout = model, url.rstrip("/"), timeout
        self.http = session or requests.Session()

    def chat_json(self, system: str, user: str, *, timeout: float | None = None) -> object:
        try:
            r = self.http.post(
                f"{self.url}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "think": False,  # thinking models (qwen3) reason at length first; others accept and ignore it
                    "format": "json",
                    "options": {"temperature": 0},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                },
                timeout=self.timeout if timeout is None else min(self.timeout, timeout),
            )
        except requests.ConnectionError as e:  # also ConnectTimeout: Ollama is not there at all
            raise ModelUnavailable(type(e).__name__) from e
        except requests.Timeout as e:  # read timeout: this input is slow
            raise ModelTimeout("timeout") from e
        except requests.RequestException as e:
            raise ModelTimeout(type(e).__name__) from e
        if r.status_code == 404:  # {"error": "model '...' not found"}
            raise ModelUnavailable("model missing")
        if r.status_code >= 500:
            raise ModelTimeout(f"ollama {r.status_code}")
        if r.status_code != 200:
            raise ModelInvalid(f"ollama {r.status_code}")
        try:
            return json.loads(r.json()["message"]["content"])
        except (KeyError, TypeError, ValueError) as e:
            raise ModelInvalid("not json") from e

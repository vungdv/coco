"""Whether the local model can be asked (assistant.dependencies): Ollama answers and has the model. It asks the model
nothing, so it does not load it."""

import httpx2

from assistant.adapters.http import CHECK_TIMEOUT_SECONDS, no_answer_is_unavailable
from assistant.failures import Unavailable


class OllamaCheck:
    def __init__(self, url: str, name: str, *, http: httpx2.Client | None = None) -> None:
        self._http = http or httpx2.Client(timeout=CHECK_TIMEOUT_SECONDS)
        self._url = f"{url.rstrip('/')}/api/show"
        self._name = name

    def check(self) -> None:
        with no_answer_is_unavailable("model", "model"):
            r = self._http.post(self._url, json={"model": self._name})
        if r.status_code == 404:
            raise Unavailable("model: not found", "model.not_found")
        if r.status_code != 200:
            raise Unavailable(f"model: HTTP {r.status_code}", f"model.http_{r.status_code}")

"""The check of the local model, against a stand-in for Ollama."""

import json

import httpx2
import pytest

from assistant.adapters.model_check import OllamaCheck
from assistant.failures import Unavailable


def ollama(answer: httpx2.Response | Exception, seen: list[httpx2.Request] | None = None) -> OllamaCheck:
    def handle(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return OllamaCheck("http://ollama.test/", "m:7b", http=httpx2.Client(transport=httpx2.MockTransport(handle)))


def test_a_model_that_is_there_passes_and_is_asked_nothing() -> None:
    """Given Ollama with the model, when it is checked, then only the model's description is asked for: protects the
    first message from waiting for a check that keeps the model busy."""
    seen: list[httpx2.Request] = []

    ollama(httpx2.Response(200, json={}), seen).check()

    assert [(r.method, str(r.url), json.loads(r.content)) for r in seen] == [
        ("POST", "http://ollama.test/api/show", {"model": "m:7b"})
    ]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx2.Response(404, json={"error": "model 'm:7b' not found"}), "model: not found"),
        (httpx2.Response(500), "model: HTTP 500"),
        (httpx2.ConnectError("refused"), "model: ConnectError"),
        (httpx2.ReadTimeout("slow"), "model: ReadTimeout"),
    ],
    ids=["missing", "broken", "stopped", "hangs"],
)
def test_a_model_that_cannot_be_asked_says_why(answer: httpx2.Response | Exception, reason: str) -> None:
    """Given a missing model, or an Ollama that is broken, stopped or too slow, when it is checked, then the reason
    tells them apart: protects the owner from pulling a model when Ollama only had to be started."""
    with pytest.raises(Unavailable) as raised:
        ollama(answer).check()

    assert raised.value.reason == reason

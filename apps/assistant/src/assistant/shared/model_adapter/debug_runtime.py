"""NOCOMMIT (CI refuses this word): `ModelRuntime` that prints each HTTP body to and from the model on stderr.

Used by the router only when `LLM_DEBUG_HTTP=1`. It prints customers' words, which the log must never hold (NFR-3).
"""

from __future__ import annotations

import json
import sys
from typing import Any

import httpx2

from assistant.shared.model_adapter.runtime import ModelRuntime
from assistant.shared.model_adapter.settings import ModelSettings


class DebugModelRuntime(ModelRuntime):  # NOCOMMIT
    def __init__(self, settings: ModelSettings) -> None:
        super().__init__(settings)
        _debug_http(self.model)


def _debug_http(model: Any) -> None:
    """Added to the client's own hooks, which stay."""
    hooks = model.client._client.event_hooks
    hooks["request"].append(_on_request)
    hooks["response"].append(_on_response)


async def _on_request(request: httpx2.Request) -> None:
    _show(f"LLM REQUEST {request.method} {request.url}", request.content)  # no headers: they hold the API token


async def _on_response(response: httpx2.Response) -> None:
    _show(f"LLM RESPONSE {response.status_code}", await response.aread())


def _show(title: str, body: bytes) -> None:
    try:
        text = json.dumps(json.loads(body), ensure_ascii=False, indent=2)
    except ValueError:
        text = body.decode(errors="replace")
    print(f"\n=== {title}\n{text}", file=sys.stderr, flush=True)

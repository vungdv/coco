"""The reader's side of the Event Queue API (ADR-0026): it only publishes. `POST /functions/v1/event-queue/publish`
with the restaurant's API key (supabase/functions/event-queue/openapi.yaml)."""

from __future__ import annotations

from typing import Any, Protocol

import requests


class QueueUnavailable(RuntimeError):
    """The queue cannot be reached, or refuses our key: every call would fail alike. Try again later."""


class Publisher(Protocol):
    def publish(self, queue: str, event: dict[str, Any]) -> None: ...


class SupabaseQueuePublisher:
    def __init__(
        self, supabase_url: str, api_key: str, *, timeout: float = 30.0, session: requests.Session | None = None
    ) -> None:
        self._url = f"{supabase_url.rstrip('/')}/functions/v1/event-queue/publish"
        self._key, self._timeout = api_key, timeout
        self._http = session or requests.Session()

    def publish(self, queue: str, event: dict[str, Any]) -> None:
        try:
            r = self._http.post(
                self._url,
                json={"queue": queue, "event": event},
                timeout=self._timeout,
                headers={"x-api-key": self._key},
            )
        except requests.RequestException as e:
            raise QueueUnavailable(f"event queue publish: {type(e).__name__}") from e
        if r.status_code in (401, 403, 404, 408, 429) or r.status_code >= 500:
            raise QueueUnavailable(f"event queue publish: HTTP {r.status_code}")
        if r.status_code != 201:
            raise ValueError(f"event queue publish refused the request: HTTP {r.status_code}")

    def close(self) -> None:
        self._http.close()

"""The event queue in Supabase (ADR-0026), reached through the Event Queue API: an Edge Function that checks the
restaurant's API key (supabase/functions/event-queue/openapi.yaml). Nothing here names a restaurant: the key's is the
only one a call can reach.

`consume` takes the oldest ready event under a lease, and `ack` removes it. An event that is never acked becomes ready
again when its lease runs out, so a crash loses nothing."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self

import httpx2

from assistant.event import CloudEvent


@dataclass(frozen=True)
class Delivery:
    """An event taken from the queue, with the lease that `ack` gives back."""

    event: CloudEvent
    seq: int
    lease: str


class EventQueue:
    def __init__(self, supabase_url: str, api_key: str, *, http: httpx2.Client | None = None) -> None:
        self._http = http or httpx2.Client()
        self._url = f"{supabase_url.rstrip('/')}/functions/v1/event-queue"
        self._headers = {"x-api-key": api_key}

    def consume(self, queues: Sequence[str]) -> Delivery | None:
        """The oldest ready event of the first of `queues` that has one, or None when none has. While the head of a
        queue is leased, the queues after it are not served."""
        r = self._post("consume", {"queues": list(queues)}, expected=(200, 204))
        if r.status_code == 204:
            return None
        body = r.json()
        return Delivery(CloudEvent.model_validate(body["event"]), int(body["seq"]), str(body["lease"]))

    def ack(self, delivery: Delivery) -> None:
        """Remove the event. Raises when the lease is no longer held: the event was handed out again, or is gone."""
        self._post("ack", {"seq": delivery.seq, "lease": delivery.lease}, expected=(204,))

    def _post(self, path: str, body: dict[str, object], *, expected: tuple[int, ...]) -> httpx2.Response:
        r = self._http.post(f"{self._url}/{path}", json=body, headers=self._headers)
        if r.status_code not in expected:
            # Only the status: the Problem Details body may quote the event, and the event may hold a customer's words.
            raise QueueError(f"event queue {path}: HTTP {r.status_code}")
        return r

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class QueueError(RuntimeError):
    """The Event Queue API did not do what was asked: a bad key (401), a lease no longer held (409), a fault (5xx)..."""

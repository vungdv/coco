"""The event queue in Supabase (ADR-0026), reached through the Event Queue API: an Edge Function that checks the
restaurant's API key (supabase/functions/event-queue/openapi.yaml). Nothing here names a restaurant: the key's is the
only one a call can reach. It implements the port in assistant.event_queue, which says what each call does."""

from collections.abc import Sequence
from typing import Self

import httpx2

from assistant.adapters.http import TIMEOUT_SECONDS, UNAVAILABLE, no_answer_is_unavailable
from assistant.event import CloudEvent
from assistant.event_queue import Delivery
from assistant.failures import Failure, Unavailable


class EventQueueClient:
    def __init__(self, supabase_url: str, api_key: str, *, http: httpx2.Client | None = None) -> None:
        self._http = http or httpx2.Client(timeout=TIMEOUT_SECONDS)
        self._url = f"{supabase_url.rstrip('/')}/functions/v1/event-queue"
        self._headers = {"x-api-key": api_key}

    def consume(self, queues: Sequence[str]) -> Delivery | None:
        r = self._post("consume", {"queues": list(queues)}, expected=(200, 204))
        if r.status_code == 204:
            return None
        body = r.json()
        return Delivery(CloudEvent.model_validate(body["event"]), int(body["seq"]), str(body["lease"]))

    def ack(self, delivery: Delivery) -> None:
        self._post("ack", {"seq": delivery.seq, "lease": delivery.lease}, expected=(204,))

    def release(self, delivery: Delivery) -> None:
        self._post("nack", {"seq": delivery.seq, "lease": delivery.lease}, expected=(204,))

    def publish(self, queue: str, event: CloudEvent) -> None:
        envelope = event.model_dump(mode="json", exclude_none=True)
        self._post("publish", {"queue": queue, "event": envelope}, expected=(201,))

    def _post(self, path: str, body: dict[str, object], *, expected: tuple[int, ...]) -> httpx2.Response:
        with no_answer_is_unavailable(f"event queue {path}"):
            r = self._http.post(f"{self._url}/{path}", json=body, headers=self._headers)
        if r.status_code not in expected:
            # Only the status: the Problem Details body may quote the event, and the event may hold a customer's words.
            reason = f"event queue {path}: HTTP {r.status_code}"
            # The queue never reads an event's data, so its own fault (500) is not the event's either.
            if r.status_code in UNAVAILABLE or r.status_code == 500:
                raise Unavailable(reason)
            raise QueueError(reason)
        return r

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class QueueError(Failure):
    """The Event Queue API answered, and did not do what was asked: a lease no longer held (409), an event it refuses
    (422)..."""

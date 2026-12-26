"""The event queue in Supabase (ADR-0026), reached through the Event Queue API: an Edge Function that checks the
restaurant's API key (supabase/functions/event-queue/openapi.yaml). Nothing here names a restaurant: the key's is the
only one a call can reach. It implements the port in assistant.event_queue, which says what each call does."""

from collections.abc import Sequence
from typing import Self

import httpx2
from opentelemetry.metrics import Meter

from assistant.adapters.http import (
    CHECK_TIMEOUT_SECONDS,
    NO_METER,
    TIMEOUT_SECONDS,
    UNAVAILABLE,
    TimedHttp,
    no_answer_is_unavailable,
)
from assistant.event import CloudEvent
from assistant.event_queue import Delivery
from assistant.failures import Failure, Unavailable

PATH = "/functions/v1/event-queue"


class EventQueueClient:
    def __init__(
        self, supabase_url: str, api_key: str, *, http: httpx2.Client | None = None, meter: Meter = NO_METER
    ) -> None:
        self._untimed = http or httpx2.Client(timeout=TIMEOUT_SECONDS)
        self._http = TimedHttp(self._untimed, meter)
        self._supabase_url = supabase_url.rstrip("/")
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

    def check(self) -> None:
        """Count the events that wait, which takes none (assistant.dependencies). The answer also proves the API key,
        and that the database answers. It is no work on an event, so it is not timed with the calls that are."""
        with no_answer_is_unavailable("event queue depth", "event_queue"):
            r = self._untimed.get(
                f"{self._supabase_url}{PATH}/depth",
                params={"queue": "inbox.zalo"},
                headers=self._headers,
                timeout=CHECK_TIMEOUT_SECONDS,
            )
        if r.status_code != 200:
            raise _refusal("depth", r)
        try:
            int(r.json()["depth"])
        except (ValueError, KeyError, TypeError):  # something else answers here, such as a Wi-Fi login page
            raise QueueError("event queue depth: an answer that is not a depth") from None

    def _post(self, call: str, body: dict[str, object], *, expected: tuple[int, ...]) -> httpx2.Response:
        path = f"{PATH}/{call}"
        with no_answer_is_unavailable(f"event queue {call}", "event_queue"):
            r = self._http.request(
                "POST", f"{self._supabase_url}{path}", template=path, json=body, headers=self._headers
            )
        if r.status_code not in expected:
            raise _refusal(call, r)
        return r

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _refusal(call: str, r: httpx2.Response) -> Failure:
    """The failure an answer means. Only the status: the Problem Details body may quote the event, and the event may
    hold a customer's words."""
    reason, error_type = f"event queue {call}: HTTP {r.status_code}", f"event_queue.http_{r.status_code}"
    # The queue never reads an event's data, so its own fault (500) is not the event's either.
    if r.status_code in UNAVAILABLE or r.status_code == 500:
        return Unavailable(reason, error_type)
    return QueueError(reason, error_type)


class QueueError(Failure):
    """The Event Queue API answered, and did not do what was asked: a lease no longer held (409), an event it refuses
    (422)..."""

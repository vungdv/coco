"""The Event Queue API (supabase/functions/event-queue/openapi.yaml), with one restaurant's API key."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

import requests

from chaos_zalo_reader.scenarios import INBOX, Body, cannot_order


@dataclass(frozen=True)
class Taken:
    seq: int
    lease: str
    id: str  # nothing else of the event is kept: it may be a customer's


class QueueClient:
    def __init__(self, supabase_url: str, api_key: str) -> None:
        self._url = f"{supabase_url.rstrip('/')}/functions/v1/event-queue"
        self._http = requests.Session()
        self._http.headers.update({"x-api-key": api_key, "content-type": "application/json"})

    def publish(self, body: Body) -> int:
        """The status the queue answers. Raises when the message could become an order: then nothing is sent."""
        if not cannot_order(body):
            raise ValueError("this message could become an order, so it is not sent")
        return self._post("publish", body).status_code

    def depth(self) -> int:
        r = self._http.get(f"{self._url}/depth", params={"queue": INBOX}, timeout=30)
        r.raise_for_status()
        return int(r.json()["depth"])

    def take(self) -> Taken | None:
        """The first event, if nobody holds it."""
        r = self._post("consume", {"queues": [INBOX]})
        r.raise_for_status()
        if r.status_code == 204:
            return None
        body = r.json()
        return Taken(body["seq"], body["lease"], str(body["event"]["id"]))

    def remove(self, taken: Taken) -> None:
        self._post("ack", {"seq": taken.seq, "lease": taken.lease})

    def give_back(self, taken: Taken) -> None:
        self._post("nack", {"seq": taken.seq, "lease": taken.lease})

    def _post(self, path: str, body: Body | dict[str, Any]) -> requests.Response:
        # json.dumps writes half an emoji as an escape, as JavaScript does.
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        while True:
            r = self._http.post(f"{self._url}/{path}", data=raw, timeout=30)
            if r.status_code != 429:  # the rate limit is for each key, and ends within a minute
                return r
            time.sleep(5)

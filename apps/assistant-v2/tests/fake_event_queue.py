"""A stand-in for the Event Queue API (supabase/functions/event-queue/openapi.yaml), served over HTTP to the real
client through `httpx2.MockTransport`. It keeps the rules the client relies on: the oldest event first, a leased head
holds back the queues after it, `ack` and `nack` need the lease that `consume` gave, and a published event waits in its
queue."""

import json
import uuid
from pathlib import Path
from typing import Any

import httpx2

from tests.data.sample import SAMPLE

API_KEY = "test-key"
SUPABASE_URL = "http://supabase.test"


class FakeEventQueueApi:
    def __init__(self) -> None:
        self.queues: dict[str, list[dict[str, Any]]] = {}  # queue -> rows of {seq, lease, event}
        self.requests: list[httpx2.Request] = []
        self._seq = 0

    def publish(self, queue: str, event: dict[str, Any]) -> None:
        self._seq += 1
        self.queues.setdefault(queue, []).append({"seq": self._seq, "lease": None, "event": event})

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._handle))

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.headers.get("x-api-key") != API_KEY:
            return httpx2.Response(401, json={"title": "Unauthorized", "status": 401})
        if request.url.path == "/functions/v1/event-queue/depth":
            return httpx2.Response(200, json={"depth": len(self.queues.get(request.url.params["queue"], []))})
        body = json.loads(request.content)
        match request.url.path:
            case "/functions/v1/event-queue/consume":
                return self._consume(body["queues"])
            case "/functions/v1/event-queue/ack":
                return self._ack(body["seq"], body["lease"])
            case "/functions/v1/event-queue/nack":
                return self._nack(body["seq"], body["lease"])
            case "/functions/v1/event-queue/publish":
                self.publish(body["queue"], body["event"])
                return httpx2.Response(201)
        return httpx2.Response(404)

    def _consume(self, queues: list[str]) -> httpx2.Response:
        for name in queues:
            if not (rows := self.queues.get(name)):
                continue
            head = rows[0]
            if head["lease"]:
                return httpx2.Response(204)
            head["lease"] = str(uuid.uuid4())
            return httpx2.Response(200, json=head)
        return httpx2.Response(204)

    def _ack(self, seq: int, lease: str) -> httpx2.Response:
        for rows in self.queues.values():
            for row in rows:
                if row["seq"] == seq and row["lease"] == lease:
                    rows.remove(row)
                    return httpx2.Response(204)
        return httpx2.Response(409, json={"title": "Conflict", "status": 409})

    def _nack(self, seq: int, lease: str) -> httpx2.Response:
        for row in (row for rows in self.queues.values() for row in rows):
            if row["seq"] == seq and row["lease"] == lease:
                row["lease"] = None
                return httpx2.Response(204)
        return httpx2.Response(409, json={"title": "Conflict", "status": 409})


def events_of(path: Path) -> list[dict[str, Any]]:
    """The CloudEvents of a JSON Lines file, one on each line."""
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def sample_events() -> list[dict[str, Any]]:
    """The CloudEvents of the sample input file."""
    return events_of(SAMPLE)

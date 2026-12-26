"""The local Supabase, and a restaurant on it that only the chaos uses. It never talks to another computer: the
address is fixed, so a wrong setting cannot put these messages in a real restaurant's queue."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime, timedelta

import requests

from chaos_zalo_reader.scenarios import INBOX, Body

URL = "http://127.0.0.1:54321"
# The local Supabase's well-known service key (supabase start prints it); it works only against that local stack.
SERVICE_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImV4cCI6MTk4MzgxMjk5Nn0."
    "EGIM96RAZx35lJzdJsyH-qQwv8Hdp7fsn3W0YpN81IU"
)
RESTAURANT = "c4a05c4a-05c4-4a05-8c4a-05c4a05c4a05"
# A key each, as at the shop, because the rate limit is for each key. They open only this restaurant, only locally.
READER_KEY = "chaos-local-reader"
ASSISTANT_KEY = "chaos-local-assistant"


class NotReady(RuntimeError):
    """The local stack cannot be used; the message says what to start."""


class LocalPipeline:
    def __init__(self) -> None:
        self._http = requests.Session()
        self._service = {"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"}

    def prepare(self) -> None:
        """Make the restaurant and its keys, if they are not there yet, and empty its queue."""
        try:
            self._insert("restaurants", "id", {"id": RESTAURANT, "name": "Chaos (local tests)"})
            for name, key in (("chaos reader", READER_KEY), ("chaos assistant", ASSISTANT_KEY)):
                row = {"name": name, "key_hash": hashlib.sha256(key.encode()).hexdigest(), "restaurant_id": RESTAURANT}
                self._insert("api_keys", "key_hash", row)
            self.empty()
            r = self._http.get(
                f"{URL}/functions/v1/event-queue/depth",
                params={"queue": INBOX},
                headers={"x-api-key": READER_KEY},
                timeout=30,
            )
        except requests.RequestException as e:
            raise NotReady("the local Supabase does not answer: run `supabase start`") from e
        if r.status_code != 200:
            raise NotReady(f"the Event Queue API answers HTTP {r.status_code}: run `supabase functions serve`")

    def publish(self, body: Body) -> int:
        """The status the queue answers. Waits when the rate limit is reached, as the reader does."""
        # json.dumps, not requests' own: it writes half an emoji as an escape, as JavaScript does.
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        while True:
            r = self._http.post(
                f"{URL}/functions/v1/event-queue/publish",
                data=raw,
                headers={"x-api-key": READER_KEY, "content-type": "application/json"},
                timeout=30,
            )
            if r.status_code != 429:
                return r.status_code
            time.sleep(5)

    def waiting(self) -> int:
        """Events in the inbox, also one the Assistant holds. Not through the API, to leave its rate limit alone."""
        r = self._http.get(
            f"{URL}/rest/v1/event_queue",
            params={"restaurant_id": f"eq.{RESTAURANT}", "queue": f"eq.{INBOX}", "select": "seq"},
            headers=self._service,
            timeout=10,
        )
        r.raise_for_status()
        return len(r.json())

    def empty(self) -> None:
        r = self._http.delete(
            f"{URL}/rest/v1/event_queue",
            params={"restaurant_id": f"eq.{RESTAURANT}"},
            headers=self._service,
            timeout=10,
        )
        r.raise_for_status()

    def portions(self, customer: str) -> int:
        """What the customer's open orders add up to, from the Order API."""
        r = self._http.get(
            f"{URL}/functions/v1/orders",
            params={"customer_id": f"zalo:{customer}", "from": f"{datetime.now(UTC) - timedelta(days=1):%Y-%m-%d}"},
            headers={"x-api-key": READER_KEY},
            timeout=30,
        )
        r.raise_for_status()
        return sum(int(o["quantity"]) for o in r.json()["orders"])

    def _insert(self, table: str, unique: str, row: dict[str, str]) -> None:
        r = self._http.post(
            f"{URL}/rest/v1/{table}",
            params={"on_conflict": unique},
            json=row,
            headers=self._service | {"Prefer": "resolution=ignore-duplicates,return=minimal"},
            timeout=10,
        )
        r.raise_for_status()

"""A restaurant and an API key of their own on the local Supabase, for the tests that publish to it
(`pytest -m supabase`; `supabase start`, then `supabase functions serve`)."""

from __future__ import annotations

import hashlib
import os
import uuid

import requests

LOCAL_URL = "http://127.0.0.1:54321"
# The local Supabase's well-known service key (supabase start prints it); it works only against that local stack.
LOCAL_SERVICE_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImV4cCI6MTk4MzgxMjk5Nn0."
    "EGIM96RAZx35lJzdJsyH-qQwv8Hdp7fsn3W0YpN81IU"
)


class LocalSupabase:
    """A restaurant and an API key of their own on the local Supabase, so the suite touches no one else's events. The
    service key is used only here, to set up and to move time (expire leases); the queue under test gets the API key."""

    def __init__(self) -> None:
        self.url = os.environ.get("SUPABASE_TEST_URL", LOCAL_URL)
        service = os.environ.get("SUPABASE_TEST_SERVICE_KEY", LOCAL_SERVICE_KEY)
        self._rest = f"{self.url}/rest/v1"
        self._headers = {"apikey": service, "Authorization": f"Bearer {service}", "Prefer": "return=minimal"}
        self.restaurant = str(uuid.uuid4())
        self.api_key = f"contract-{uuid.uuid4()}"
        self._call("POST", "restaurants", json={"id": self.restaurant, "name": "queue contract test"})
        self._call(
            "POST",
            "api_keys",
            json={
                "name": "queue contract test",
                "key_hash": hashlib.sha256(self.api_key.encode()).hexdigest(),
                "restaurant_id": self.restaurant,
            },
        )

    def _call(self, method: str, path: str, **kw) -> requests.Response:
        r = requests.request(method, f"{self._rest}/{path}", headers=self._headers, timeout=10, **kw)
        r.raise_for_status()
        return r

    def empty(self) -> None:
        self._call("DELETE", f"event_queue?restaurant_id=eq.{self.restaurant}")

    def let_leases_run_out(self) -> None:
        """Time passes: every event in flight is ready again."""
        self._call(
            "PATCH",
            f"event_queue?restaurant_id=eq.{self.restaurant}&lease_id=not.is.null",
            json={"leased_until": "2000-01-01T00:00:00Z"},
        )

    def login_qr_rows(self) -> list[dict]:
        """The restaurant's stored login QR code rows, read with the service key."""
        return self._call("GET", f"zalo_login_qr?restaurant_id=eq.{self.restaurant}").json()

    def drop(self) -> None:
        self.empty()
        self._call("DELETE", f"zalo_login_qr?restaurant_id=eq.{self.restaurant}")
        self._call("DELETE", f"api_keys?restaurant_id=eq.{self.restaurant}")
        self._call("DELETE", f"restaurants?id=eq.{self.restaurant}")

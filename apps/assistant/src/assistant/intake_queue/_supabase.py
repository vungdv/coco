"""The event queue in Supabase (ADR-0026): the `EventQueue` port over the Event Queue API, an Edge Function that checks
the restaurant's API key and calls the queue functions (supabase/functions/event-queue/openapi.yaml).

The restaurant is the key's: nothing here names one. Delivery is at least once, under a lease: an event the process
holds and never acks becomes ready again when the lease ends, so a restart needs no recovery at open. `ack` and `nack`
send the lease the server gave at `consume`; a 409 means the event was handed out again (or is gone), and raises
StateError, as the other adapters do for a late answer (ADR-0025).

`consume(wait=...)` asks again at an interval until it has an event (the wait is a polling loop, not a server push).
Spec: docs/specs/order-assistant/2.design-supabase-queue.md.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence

import requests

from assistant.intake_queue._event import CloudEvent
from assistant.intake_queue._port import QueueUnavailable, QueueUnreachable, StateError
from assistant.shared.timeouts import connect_and_read

POLL_INTERVAL_SECONDS = 1.0  # how long an idle consume waits before it asks again


class SupabaseEventQueue:
    recovered = 0  # nothing is put back at open: an event left in flight becomes ready when its lease ends

    def __init__(
        self,
        supabase_url: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        poll_interval: float = POLL_INTERVAL_SECONDS,
        session: requests.Session | None = None,
    ) -> None:
        self._url = f"{supabase_url.rstrip('/')}/functions/v1/event-queue"
        self._key, self._timeout, self._poll = api_key, timeout, poll_interval
        self._http = session or requests.Session()
        self._lock = threading.Lock()
        self._out: dict[int, tuple[CloudEvent, int, str]] = {}  # in flight, by object identity: (event, seq, lease)
        self._stop = threading.Event()

    def _call(self, method: str, path: str, body: dict | None = None, params: dict | None = None) -> requests.Response:
        try:
            r = self._http.request(
                method,
                f"{self._url}/{path}",
                json=body,
                params=params,
                timeout=connect_and_read(self._timeout),
                headers={"x-api-key": self._key},
            )
        except (
            requests.ConnectionError,
            requests.Timeout,
        ) as e:  # may pass by itself: a dropped connection, a slow answer
            raise QueueUnreachable(f"event queue {path}: {type(e).__name__}") from e
        except requests.RequestException as e:
            raise QueueUnavailable(f"event queue {path}: {type(e).__name__}") from e
        if r.status_code in (408, 429) or r.status_code >= 500:
            raise QueueUnreachable(f"event queue {path}: HTTP {r.status_code}")
        if r.status_code in (401, 403, 404):
            raise QueueUnavailable(f"event queue {path}: HTTP {r.status_code}")
        return r

    @staticmethod
    def _rejected(path: str, r: requests.Response) -> ValueError:
        return ValueError(f"event queue {path} refused the request: HTTP {r.status_code}")

    def _held(self, event: CloudEvent) -> tuple[int, str]:
        with self._lock:
            if (held := self._out.get(id(event))) is None:
                raise StateError(f"event {event.id} is not in flight under this object")
            return held[1], held[2]

    def _release(self, event: CloudEvent) -> None:
        with self._lock:
            self._out.pop(id(event), None)

    # --- port -------------------------------------------------------------------------------------------------------

    def publish(self, queue: str, event: CloudEvent) -> None:
        r = self._call("POST", "publish", {"queue": queue, "event": event.to_dict()})
        if r.status_code != 201:
            raise self._rejected("publish", r)

    def consume(self, queues: Sequence[str], *, wait: float = 0) -> CloudEvent | None:
        if not queues:
            return None
        deadline = time.monotonic() + wait
        while True:
            r = self._call("POST", "consume", {"queues": list(queues)})
            if r.status_code == 200:
                got = r.json()
                event = CloudEvent.from_dict(got["event"])
                with self._lock:  # the event stays in the map, so its id is not reused
                    self._out[id(event)] = (event, int(got["seq"]), str(got["lease"]))
                return event
            if r.status_code != 204:
                raise self._rejected("consume", r)
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self._stop.wait(min(self._poll, remaining)):
                return None

    def ack(self, event: CloudEvent) -> None:
        seq, lease = self._held(event)
        r = self._call("POST", "ack", {"seq": seq, "lease": lease})
        self._release(event)
        self._answer("ack", event, r)

    def nack(self, event: CloudEvent, *, requeue: bool = True) -> None:
        seq, lease = self._held(event)
        r = self._call("POST", "nack", {"seq": seq, "lease": lease, "requeue": requeue})
        self._release(event)
        self._answer("nack", event, r)

    def _answer(self, path: str, event: CloudEvent, r: requests.Response) -> None:
        if r.status_code == 409:
            raise StateError(f"event {event.id} is not in flight under this lease")
        if r.status_code != 204:
            raise self._rejected(path, r)

    def shutdown(self) -> None:
        """Stop a waiting consume and close the connection. Leases still held run out by themselves."""
        self._stop.set()
        self._http.close()

    # --- not part of the port: for tests, the check at the start (ADR-0032) and the depth metric to come (TD-5) ---

    def depth(self, queue: str) -> int:
        """Events of `queue` that are ready or in flight."""
        r = self._call("GET", "depth", params={"queue": queue})
        if r.status_code != 200:
            raise self._rejected("depth", r)
        return int(r.json()["depth"])

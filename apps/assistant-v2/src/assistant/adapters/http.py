"""What the two Supabase clients share: the time limit of a call, how long each call took, and which failures mean that
the service is down or refuses the key (docs/specs/order-assistant/2.design-worker-failures.md, 5)."""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx2
from opentelemetry.metrics import Meter, NoOpMeter

from assistant.failures import Unavailable

# For each step of a call: to connect, to send, and to wait for the answer. The library's own 5 s may be too short for
# an Edge Function that starts cold.
TIMEOUT_SECONDS = 10.0

# The same for a check of a service (assistant.dependencies): shorter, as a person or a monitor waits for the result.
CHECK_TIMEOUT_SECONDS = 5.0

UNAVAILABLE = frozenset({401, 403, 429, 502, 503, 504})

NO_METER: Meter = NoOpMeter("assistant")

# The boundaries the OpenTelemetry HTTP conventions name for this number.
_BOUNDARIES = (0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10)


class TimedHttp:
    """Sends requests, and records `http.client.request.duration` for each (docs/specs/monitoring/2.design.md,
    "Standard names"), with the names of the OpenTelemetry HTTP conventions v1.46.0.

    Not OpenTelemetry's own httpx instrumentation: 0.67b2 gives this number no `url.template`, records no call that got
    no answer, and writes the full address, which names the customer, into its span."""

    def __init__(self, http: httpx2.Client, meter: Meter) -> None:
        self._http = http
        self._duration = meter.create_histogram(
            "http.client.request.duration",
            unit="s",
            description="Duration of HTTP client requests.",
            explicit_bucket_boundaries_advisory=_BOUNDARIES,
        )

    def request(self, method: str, url: str, *, template: str, **request: Any) -> httpx2.Response:
        """Send the request. `template` is the address's fixed path: never a value that belongs to one event."""
        address = httpx2.URL(url)
        labels: dict[str, str | int] = {
            "http.request.method": method,
            "url.template": template,
            "server.address": address.host,
            "server.port": address.port or (443 if address.scheme == "https" else 80),
        }
        started = time.perf_counter()
        try:
            r = self._http.request(method, url, **request)
        except Exception as error:
            self._duration.record(time.perf_counter() - started, labels | {"error.type": type(error).__name__})
            raise
        labels["http.response.status_code"] = r.status_code
        if r.status_code >= 400:
            labels["error.type"] = str(r.status_code)
        self._duration.record(time.perf_counter() - started, labels)
        return r

    def close(self) -> None:
        self._http.close()


@contextmanager
def no_answer_is_unavailable(service: str, part: str) -> Iterator[None]:
    """A call that got no answer (refused, reset, closed or too slow) raises Unavailable. `service` names the call in
    the log, and `part` names what was called in the numbers."""
    try:
        yield
    except httpx2.TransportError as error:
        raise Unavailable(f"{service}: {type(error).__name__}", f"{part}.{_why_no_answer(error)}") from None


def _why_no_answer(error: httpx2.TransportError) -> str:
    match error:
        case httpx2.TimeoutException():
            return "timeout"
        case httpx2.ReadError() | httpx2.WriteError() | httpx2.CloseError() | httpx2.ProtocolError():
            return "connection_lost"
    return "no_connection"

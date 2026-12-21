"""W3C Trace Context helpers: a new `traceparent`, the `trace_id` that log lines carry, and the current trace for the
spans of a call (AGENTS.md P3.1)."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import context
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator


def new_traceparent() -> str:
    """A new trace: version 00, a random trace id and parent id, sampled."""
    return f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"


def current_traceparent() -> str:
    """The `traceparent` of the current span, so whoever reads the event continues this trace; a new trace when no span
    is recording (telemetry off)."""
    carrier: dict[str, str] = {}
    TraceContextTextMapPropagator().inject(carrier)
    return carrier.get("traceparent") or new_traceparent()


def trace_id(traceparent: str | None) -> str:
    """The trace id of a `traceparent`, or "-" when there is none or it is malformed."""
    parts = (traceparent or "").split("-")
    return parts[1] if len(parts) == 4 and len(parts[1]) == 32 else "-"


@contextmanager
def traced(traceparent: str | None) -> Iterator[None]:
    """Make `traceparent` the current trace, so the spans made inside (the model call's) belong to it. A missing or
    malformed value leaves the current context as it is."""
    carrier = {"traceparent": traceparent} if traceparent else {}
    token = context.attach(TraceContextTextMapPropagator().extract(carrier))
    try:
        yield
    finally:
        context.detach(token)

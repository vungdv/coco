"""W3C Trace Context helpers: a new `traceparent`, and the `trace_id` that log lines carry (AGENTS.md P3.1)."""

from __future__ import annotations

import secrets


def new_traceparent() -> str:
    """A new trace: version 00, a random trace id and parent id, sampled."""
    return f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"


def trace_id(traceparent: str | None) -> str:
    """The trace id of a `traceparent`, or "-" when there is none or it is malformed."""
    parts = (traceparent or "").split("-")
    return parts[1] if len(parts) == 4 and len(parts[1]) == 32 else "-"

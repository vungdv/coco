"""The two limits of every `requests` call in the loop: one to connect, one for the answer (order-intake 2.design.md
"Health check")."""

from __future__ import annotations

CONNECT_TIMEOUT_SECONDS = 5.0  # a host that is up accepts in well under a second; room for two lost packets


def connect_and_read(seconds: float) -> tuple[float, float]:
    """The `timeout` of a call that may wait `seconds` for its answer. `requests` applies the first limit to each
    address of the host in turn, so a long one adds up when none of them answers. Nothing has been sent by then, so
    giving up early cannot send an order twice."""
    return min(CONNECT_TIMEOUT_SECONDS, seconds), seconds

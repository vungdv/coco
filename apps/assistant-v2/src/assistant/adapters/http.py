"""What the two Supabase clients share: the time limit of a call, and which failures mean that the service is down or
refuses the key (docs/specs/order-assistant/2.design-worker-failures.md, 5)."""

from collections.abc import Iterator
from contextlib import contextmanager

import httpx2

from assistant.failures import Unavailable

# For each step of a call: to connect, to send, and to wait for the answer. The library's own 5 s may be too short for
# an Edge Function that starts cold.
TIMEOUT_SECONDS = 10.0

UNAVAILABLE = frozenset({401, 403, 429, 502, 503, 504})


@contextmanager
def no_answer_is_unavailable(service: str) -> Iterator[None]:
    """A call that got no answer (refused, reset, closed or too slow) raises Unavailable."""
    try:
        yield
    except httpx2.TransportError as error:
        raise Unavailable(f"{service}: {type(error).__name__}") from None

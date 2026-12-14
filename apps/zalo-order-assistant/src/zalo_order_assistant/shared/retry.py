"""The Assistant's one retry policy, for every outbound call: the model, the Order API, the claim and the ack
(ADR-0019; order-intake 2.design.md "Retry policy").

Exponential backoff with a cap. What counts against an event's tries is decided by the failure kind, not here: only a
per-message failure counts one; a systemic failure is retried without counting (order-intake 6.3, 6.4).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RetryPolicy:
    base_seconds: float = 2.0
    max_seconds: float = 60.0

    def delay(self, n: int) -> float:
        """The wait after the `n`th failure in a row (from 1): base, doubled each time, never above the cap."""
        return float(min(self.base_seconds * (2 ** (n - 1)), self.max_seconds))

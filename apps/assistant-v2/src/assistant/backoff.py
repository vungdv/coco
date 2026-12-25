"""How long the worker waits after a failure: exponential backoff with full jitter
(docs/specs/order-assistant/2.design-worker-failures.md, 6)."""

import random

FIRST_SECONDS = 2.0
LONGEST_SECONDS = 60.0


class Backoff:
    """The step doubles with each failure in a row, up to the longest. Each wait is a random time up to the step:
    restaurants share one Supabase, and must not all come back at once."""

    def __init__(self) -> None:
        self._step = FIRST_SECONDS

    def next(self) -> float:
        """The seconds to wait after one more failure."""
        step, self._step = self._step, min(self._step * 2, LONGEST_SECONDS)
        return random.uniform(0, step)

    def reset(self) -> None:
        """Something worked: the next failure is a first one again."""
        self._step = FIRST_SECONDS

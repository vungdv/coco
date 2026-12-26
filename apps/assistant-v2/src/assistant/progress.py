"""Whether the loop goes on, for whoever asks from another thread (ADR-0033). The loop notes each step; the readers only
read."""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager


class Progress:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last = clock()
        self._stop: threading.Event | None = None  # the run's, while the loop runs

    def step(self) -> None:
        """The loop took a step, or starts a wait."""
        self._last = self._clock()

    def silent_seconds(self) -> float:
        """Since the loop last took a step or began a wait."""
        return self._clock() - self._last

    @contextmanager
    def running(self, stop: threading.Event) -> Iterator[None]:
        """The loop runs inside the block, until `stop` is set."""
        self._stop = stop
        try:
            yield
        finally:
            self._stop = None

    @property
    def taking_events(self) -> bool:
        """False before the loop starts, once it is asked to stop, and after it ended for any reason."""
        stop = self._stop
        return stop is not None and not stop.is_set()

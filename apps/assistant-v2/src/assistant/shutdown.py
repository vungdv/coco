"""Graceful shutdown: Ctrl+C (SIGINT), a closed terminal (SIGHUP) or `kill` (SIGTERM) asks the run to stop after the
event it is on, so that event is acked and none waits out its lease. A second signal stops it at once, for a call that
hangs: the event in hand is not acked and comes back when its lease runs out, as after any failure. SIGKILL and a power
cut cannot be caught; the queue's lease and the line's key keep those safe too
(docs/specs/order-assistant/2.design-assistant-v2-order-book.md, 3.1)."""

import signal
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType

SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class Shutdown:
    """The stop the worker checks, and the signal that set it."""

    def __init__(self) -> None:
        self.stop = threading.Event()
        self.signal: int | None = None

    @contextmanager
    def on_signals(self) -> Iterator[None]:
        """Inside the block, each of SIGNALS asks for a stop; the handlers that were there before come back after it."""
        previous = {signum: signal.signal(signum, self._on_signal) for signum in SIGNALS}
        try:
            yield
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)

    def exit_code(self) -> int:
        """0 when no signal stopped the run, else 128 plus the signal's number, as a shell reports it."""
        return 0 if self.signal is None else 128 + self.signal

    def _on_signal(self, signum: int, frame: FrameType | None) -> None:
        if self.stop.is_set():
            raise SystemExit(128 + signum)
        self.signal = signum
        self.stop.set()
        # Only after Ctrl+C is there a terminal to read it: after SIGHUP it is gone, and writing to it would raise.
        if signum == signal.SIGINT:
            print("stopping after the event in hand; press Ctrl+C again to stop now", file=sys.stderr)

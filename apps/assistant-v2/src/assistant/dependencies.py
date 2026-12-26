"""Whether each system the Assistant depends on answers, asked at the start (ADR-0032), when `/readyz` asks (ADR-0033)
and with each export of the numbers (monitoring 1.1). `Dependencies.results()` is the one place to read it, from any
thread.

A check is one short read that changes nothing: it saves no line, takes no event and asks the model no question.
Whatever goes wrong in one is that system's result. It hides no other result, and it stops nothing: the worker waits an
outage out by itself."""

import threading
import time
from collections.abc import Mapping
from typing import Protocol, Self

from assistant.failures import label

ROUND_SECONDS = 10.0  # for all checks together, so `/readyz` answers within a monitor's timeout
KEPT_SECONDS = 10.0  # how long results are kept, so a monitor that asks often does not load Supabase or the model

Results = Mapping[str, str | None]
"""Each system by name, with what is wrong with it, or None when it answers."""


class Dependency(Protocol):
    """A system that can be checked. The adapters implement it."""

    def check(self) -> None:
        """Ask the system for something that changes nothing. Raises when it does not answer as it should: a Failure
        (assistant.failures) with a fixed reason, or any other error, of which only the type is shown."""
        ...


class Dependencies:
    """Its systems are asked until its `with` block ends, or without end when it is used without one."""

    def __init__(self, systems: Mapping[str, Dependency]) -> None:
        self._systems = dict(systems)
        self._lock = threading.Lock()  # callers at the same time share one round
        self._kept: tuple[float, Results] | None = None
        self._changed = threading.Condition()  # a check of the round ended, or nothing is asked any more
        self._closed = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        """From now on there are no results. A round under way ends at once, so a system that hangs holds up no stop,
        and one that is asked through a closed client does not look down."""
        with self._changed:
            self._closed = True
            self._changed.notify_all()

    def results(self) -> Results:
        """The present results, at most KEPT_SECONDS old. May take up to ROUND_SECONDS, when a system hangs. Empty once
        the `with` block has ended: nobody checks any more."""
        with self._lock:
            if not self._closed and (self._kept is None or time.monotonic() - self._kept[0] > KEPT_SECONDS):
                found = self._ask_all()
                self._kept = (time.monotonic(), found)
            return {} if self._closed or self._kept is None else self._kept[1]

    def _ask_all(self) -> Results:
        """Ask every system at the same time. One with no result after ROUND_SECONDS has failed: its own timeout does
        not ensure an end, as it counts for each address of a host, and not for the name lookup."""
        found: dict[str, str | None] = {}

        def ask(name: str, system: Dependency) -> None:
            problem = None
            try:
                system.check()
            except Exception as error:
                problem = label(error)
            with self._changed:
                found[name] = problem
                self._changed.notify_all()

        # Daemon threads and no pool: a pool waits for a check that hangs, at the latest when the process ends.
        for item in self._systems.items():
            threading.Thread(target=ask, args=item, daemon=True).start()
        with self._changed:
            self._changed.wait_for(lambda: self._closed or len(found) == len(self._systems), ROUND_SECONDS)
            # A copy: a check that ends late changes nothing any more.
            return {name: found.get(name, f"no result within {ROUND_SECONDS:g} s") for name in self._systems}

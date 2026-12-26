"""The Assistant's numbers for monitoring: when it last made progress, what became of each input, how long that
took, each try, and whether the order book and the model answer. Names, units and labels are a contract:
docs/specs/monitoring/2.design.md, "Contracts: the numbers". The calls to Supabase are timed where they are made
(assistant.adapters.http).

The Assistant only says what happened. Whether that is good or bad is decided in the monitoring rules, not here. A
label's value always comes from a fixed list in the code, never from an event or an error's text (monitoring 5.1).

`messaging.*` follows the OpenTelemetry messaging conventions v1.46.0, which are still in development."""

import time
from collections.abc import Callable, Iterable

from opentelemetry.metrics import CallbackOptions, Meter, NoOpMeter, Observation

from assistant.dependencies import Results
from assistant.event import CloudEvent
from assistant.failures import Failure
from assistant.handled import Handled, Outcome

UNKNOWN_CHANNEL = "unknown"  # of an event of a type the Assistant does not read
UNKNOWN_TYPE = Handled("failed", "unknown type")  # what becomes of such an event

# The systems whose checks are sent, by their name in `Dependencies`. Not the event queue: Prometheus asks it itself.
_DEPENDENCIES = ("order_book", "model")

# One boundary is the time target of the intake objective, 600 s: the share handled in time is read from it. The first
# ones show a normal input, which takes seconds; the last ones a message that waited while the Assistant was stopped.
_INPUT_BOUNDARIES = (1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 14400, 43200)
# The boundaries the messaging conventions name for this number.
_TRY_BOUNDARIES = (0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10)


class AssistantNumbers:
    def __init__(self, meter: Meter, *, clock: Callable[[], float] = time.time) -> None:
        self._clock, self._meter = clock, meter
        self._last_progress = meter.create_gauge(
            "bep.assistant.last_progress.time", unit="s", description="When the Assistant's loop last took a step"
        )
        self._outcomes = meter.create_counter(
            "bep.input.outcomes", unit="{input}", description="Handled inputs, by what became of them"
        )
        self._input_duration = meter.create_histogram(
            "bep.input.duration",
            unit="s",
            description="From when an input was written to its outcome",
            explicit_bucket_boundaries_advisory=_INPUT_BOUNDARIES,
        )
        self._tries = meter.create_histogram(
            "messaging.process.duration",
            unit="s",
            description="Tries to handle an input; one with no error.type handled it",
            explicit_bucket_boundaries_advisory=_TRY_BOUNDARIES,
        )

    def watch_dependencies(self, results: Callable[[], Results]) -> None:
        """Send whether each system answers, read from `results` at each export. That runs on the export's own thread,
        so a system that hangs holds up one export for as long as `results` takes, and never the loop. A system with no
        result is left out: it is not known. An error in `results` leaves all of them out, and the SDK logs it."""

        def available(_: CallbackOptions) -> list[Observation]:
            found = results()
            return [
                Observation(int(found[name] is None), {"dependency": name}) for name in _DEPENDENCIES if name in found
            ]

        self._meter.create_observable_gauge(
            "bep.dependency.available",
            [available],
            description="1 for a system the Assistant depends on that answers, 0 for one that does not",
        )

    def start_at_zero(self, channel: str, outcomes: Iterable[Outcome]) -> None:
        """Send each outcome as zero, or the first failure can go uncounted (monitoring 2.7). A histogram cannot: it has
        no way to say "none yet"."""
        for outcome in outcomes:
            self._outcomes.add(0, _outcome_labels(channel, outcome))

    def progressed(self) -> None:
        """The loop took a step, or starts a wait."""
        self._last_progress.set(self._clock())

    def tried(self, channel: str, seconds: float, error: Exception | None = None) -> None:
        """One try to handle an input ended. With an error, the input is tried again."""
        labels = {"messaging.system.name": "supabase", "messaging.operation.name": "process"}
        if channel != UNKNOWN_CHANNEL:  # the queue does not say which inbox an event came from: each channel has one
            labels["messaging.destination.name"] = f"inbox.{channel}"
        if error:
            labels["error.type"] = error.error_type if isinstance(error, Failure) else type(error).__name__
        self._tries.record(seconds, labels)

    def handled(self, channel: str, event: CloudEvent, handled: Handled) -> None:
        """An input has its outcome."""
        outcome = handled.outcome
        self._outcomes.add(1, _outcome_labels(channel, outcome))
        if event.time is not None:
            # Not below zero: the clock of the computer that wrote the time may be ahead of this one.
            seconds = max(0.0, self._clock() - event.time.timestamp())
            self._input_duration.record(seconds, {"channel": channel, "status": outcome.status, "line": outcome.line})


def _outcome_labels(channel: str, outcome: Outcome) -> dict[str, str]:
    return {"channel": channel, "status": outcome.status, "reason": outcome.reason or "", "line": outcome.line}


NO_NUMBERS = AssistantNumbers(NoOpMeter("assistant"))

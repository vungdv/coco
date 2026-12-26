"""Whether the order book and the model answer, as a number (docs/specs/monitoring/2.design.md): `Dependencies` over
fake systems, read by the OpenTelemetry SDK. That the command connects it is tested in tests/test_start.py."""

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    InMemoryMetricReader,
    Metric,
    MetricExporter,
    MetricExportResult,
    MetricsData,
    PeriodicExportingMetricReader,
)

from assistant import dependencies
from assistant.dependencies import Dependencies, Results
from assistant.failures import Unavailable
from assistant.telemetry.numbers import AssistantNumbers

AVAILABLE, PROGRESS = "bep.dependency.available", "bep.assistant.last_progress.time"
SECRET, ADDRESS = "secret-key", "http://supabase.test"


class System:
    def __init__(self, check: Callable[[], object] = lambda: None) -> None:
        self.check: Callable[[], Any] = check


def down() -> None:
    raise Unavailable(f"order book: HTTP 503 at {ADDRESS} with {SECRET}")


def metrics(data: MetricsData | None) -> dict[str, Metric]:
    found = data.resource_metrics if data else []
    return {m.name: m for r in found for s in r.scope_metrics for m in s.metrics}


def available(data: MetricsData | None) -> dict[str, float]:
    metric = metrics(data).get(AVAILABLE)
    return {p.attributes["dependency"]: p.value for p in metric.data.data_points} if metric else {}  # type: ignore


def read(results: Callable[[], Results]) -> MetricsData | None:
    """One export, of these results and of one step of the loop."""
    reader = InMemoryMetricReader()
    numbers = AssistantNumbers(MeterProvider(metric_readers=[reader]).get_meter("assistant"))
    numbers.watch_dependencies(results)
    numbers.progressed()
    return reader.get_metrics_data()


class Exports(MetricExporter):
    """Keeps each export, and the time it came."""

    def __init__(self) -> None:
        super().__init__()
        self.kept: list[tuple[float, MetricsData]] = []
        self.came = threading.Event()

    def export(self, metrics_data: MetricsData, timeout_millis: float = 10_000, **kwargs: Any) -> MetricExportResult:
        self.kept.append((time.monotonic(), metrics_data))
        self.came.set()
        return MetricExportResult.SUCCESS

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        return True

    def shutdown(self, timeout_millis: float = 30_000, **kwargs: Any) -> None:
        pass


class Hanging(System):
    """Gives no answer until the test ends."""

    def __init__(self) -> None:
        self.asked, self.release = threading.Event(), threading.Event()
        super().__init__(self._hang)

    def _hang(self) -> None:
        self.asked.set()
        self.release.wait(30)


@pytest.fixture
def hanging() -> Iterator[Hanging]:
    system = Hanging()
    yield system
    system.release.set()


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_each_system_that_answers_is_1() -> None:
    """Given everything up, when the numbers are read, then the order book and the model are 1, under the name, unit
    and label of the contract, and the event queue is left out (monitoring 1.1): protects the dashboard from a renamed
    number, and from two sources for the queue that disagree."""
    data = read(Dependencies({"event_queue": System(), "order_book": System(), "model": System()}).results)

    metric = metrics(data)[AVAILABLE]
    assert metric.unit == ""  # a unit would be added to the name in Prometheus
    assert [dict(p.attributes or {}) for p in metric.data.data_points] == [
        {"dependency": "order_book"},
        {"dependency": "model"},
    ]
    assert available(data) == {"order_book": 1, "model": 1}


# --- error conditions -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("order_book", "model", "sent"),
    [
        (down, lambda: None, {"order_book": 0, "model": 1}),
        (lambda: None, down, {"order_book": 1, "model": 0}),
        (down, down, {"order_book": 0, "model": 0}),
    ],
    ids=["order book down", "model down", "both down"],
)
def test_a_system_that_is_down_is_0_and_says_nothing_more(
    order_book: Callable[[], None], model: Callable[[], None], sent: dict[str, int]
) -> None:
    """Given one system down, or both, when the numbers are read, then only what is down is 0, and no reason, key or
    address is in any number (monitoring 1.1, 5.1): protects the owner from mending the wrong system, and the key."""
    data = read(Dependencies({"order_book": System(order_book), "model": System(model)}).results)

    assert available(data) == sent
    for secret in ("503", SECRET, ADDRESS):
        assert secret not in str(data)


def test_results_that_cannot_be_read_stop_no_other_number() -> None:
    """Given results that raise, when the numbers are read, then the others are sent and this one is left out
    (monitoring 5.2): protects "the Assistant works" from a fault in the check of something else."""

    def broken() -> Results:
        raise RuntimeError("can't start new thread")

    data = read(broken)

    assert PROGRESS in metrics(data)
    assert available(data) == {}


# --- a system that hangs ----------------------------------------------------------------------------------------------


def test_a_system_that_hangs_is_0_and_the_loop_does_not_wait_for_it(
    monkeypatch: pytest.MonkeyPatch, hanging: Hanging
) -> None:
    """Given a model that hangs while the numbers are exported, when the loop takes a step, then the step does not wait,
    and the export that follows the round has the new step, the model as 0 and the order book as 1 (monitoring 1.1,
    5.2): protects the orders from the monitoring, and the other numbers from one system that hangs."""
    monkeypatch.setattr(dependencies, "ROUND_SECONDS", 1.0)
    exports = Exports()
    meters = MeterProvider(metric_readers=[PeriodicExportingMetricReader(exports, export_interval_millis=20)])
    numbers = AssistantNumbers(meters.get_meter("assistant"), clock=lambda: 42.0)

    with Dependencies({"order_book": System(), "model": hanging}) as checked:
        numbers.watch_dependencies(checked.results)
        assert hanging.asked.wait(5)
        exports.came.clear()
        started = time.monotonic()
        numbers.progressed()
        took = time.monotonic() - started
        assert exports.came.wait(5)
    meters.shutdown()

    assert took < 0.5
    first = exports.kept[0][1]
    assert available(first) == {"order_book": 1, "model": 0}
    assert [p.value for p in metrics(first)[PROGRESS].data.data_points] == [42.0]  # type: ignore[union-attr]


def test_a_stop_while_a_system_hangs_sends_the_last_numbers_at_once(hanging: Hanging) -> None:
    """Given an export that waits for a model that hangs, when the Assistant stops, then the last numbers are sent
    without waiting for the round, and no system is called down (monitoring 5.2): protects the stop from a wait of 10
    seconds, and from the error the SDK raises when a flush takes that long, which loses the last numbers."""
    exports = Exports()
    meters = MeterProvider(metric_readers=[PeriodicExportingMetricReader(exports, export_interval_millis=20)])
    numbers = AssistantNumbers(meters.get_meter("assistant"))

    with Dependencies({"order_book": System(), "model": hanging}) as checked:
        numbers.watch_dependencies(checked.results)
        assert hanging.asked.wait(5)
        numbers.progressed()
        stopped = time.monotonic()
    meters.force_flush()
    meters.shutdown()

    assert time.monotonic() - stopped < 5
    assert PROGRESS in metrics(exports.kept[-1][1])
    assert all(available(data) == {} for _, data in exports.kept)

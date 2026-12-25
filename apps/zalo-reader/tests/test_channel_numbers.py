"""The Message channel's numbers: names, units and labels, and what moves them (docs/specs/monitoring/2.design.md)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
import requests
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader, Metric
from opentelemetry.trace import NoOpTracer

import zalo_reader.main
from tests.fakes import RecordingQueue
from tests.test_adapter import make, page, raw
from zalo_reader.adapter import PollResult
from zalo_reader.channel_numbers import ChannelNumbers, CountedQueue
from zalo_reader.config import Config, ReaderConfig
from zalo_reader.events import VN_TZ, IgnoredMessage, IgnoredReason, Message, ReaderStatus
from zalo_reader.ports import PublishAborted, QueueUnavailable
from zalo_reader.retry import RetryingQueue
from zalo_reader.source import ZaloReader
from zalo_reader.telemetry import Telemetry, telemetry

TEXT, CHAT, SENDER = "nhớ để ít cơm nhé", "Chợ FPT", "An"
START = 1_798_185_600.0  # a Unix time


def message(key: str = "g1/1_u1") -> Message:
    return Message(key, CHAT, SENDER, False, TEXT, datetime(2026, 12, 25, 9, tzinfo=VN_TZ))


def ready(*messages: Message, ignored: list[IgnoredMessage] | None = None) -> PollResult:
    return PollResult(ReaderStatus.READY, list(messages), ignored or [])


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> float:
        return self.now


class Polls:
    """Returns each result in turn, then the last one again."""

    def __init__(self, *results: PollResult) -> None:
        self.results = list(results)

    def poll(self) -> PollResult:
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


class Browser:
    def ensure_open(self) -> None:
        pass

    def eval_json(self, js: str) -> Any:
        return None

    def relaunch(self) -> bool:
        return False


class Rig:
    """A reader whose numbers are kept in memory, as `main` wires it: tries are counted inside the retries."""

    def __init__(self, window: timedelta = timedelta(hours=1)) -> None:
        self.clock = Clock()
        self.exporter = InMemoryMetricReader()
        self.meters = MeterProvider(metric_readers=[self.exporter])
        self.meter = self.meters.get_meter("zalo-reader")
        self.numbers = ChannelNumbers(self.meter, window, clock=self.clock)

    def reader(self, *results: PollResult, queue: Any = None, wait: Any = lambda seconds: False) -> ZaloReader:
        counted = CountedQueue(queue or RecordingQueue(), self.numbers)
        return ZaloReader(
            RetryingQueue(counted, wait=wait), Polls(*results), Browser(), poll_interval_seconds=0, numbers=self.numbers
        )

    def metrics(self) -> dict[str, Metric]:
        data = self.exporter.get_metrics_data()
        assert data is not None
        return {m.name: m for r in data.resource_metrics for s in r.scope_metrics for m in s.metrics}

    def value(self, name: str) -> float | None:
        metric = self.metrics().get(name)
        return metric.data.data_points[0].value if metric else None

    def by(self, name: str, label: str) -> dict[Any, float]:
        return {p.attributes.get(label): p.value for p in self.metrics()[name].data.data_points}

    def state(self) -> list[str]:
        return [state for state, on in self.by("bep.channel.state", "state").items() if on == 1]

    def sent(self) -> dict[str | None, float]:
        """Tries by `error.type`; None is a message passed on."""
        return self.by("messaging.client.sent.messages", "error.type")

    def ignored(self) -> dict[str, float]:
        return self.by("bep.channel.messages.ignored", "reason")


@pytest.fixture
def rig() -> Iterator[Rig]:
    r = Rig()
    yield r
    r.meters.shutdown()


# --- main scenario --------------------------------------------------------------------------------------------------


def test_given_a_poll_with_a_message_when_it_is_published_then_every_number_has_its_name_unit_and_labels(rig: Rig):
    """Risk: a renamed number, unit or label leaves the dashboard and its alerts empty, and nobody notices."""
    rig.reader(ready(message())).run_once()

    metrics = rig.metrics()
    assert {name: m.unit for name, m in metrics.items()} == {
        "bep.channel.state": "",  # with "1", Prometheus would call it bep_channel_state_ratio
        "bep.channel.last_report.time": "s",
        "bep.channel.last_read.time": "s",
        "bep.channel.reading_window": "s",
        "messaging.client.sent.messages": "{message}",
        "bep.channel.messages.ignored": "{message}",
    }
    labels = {name: {frozenset(p.attributes) for p in m.data.data_points} for name, m in metrics.items()}
    sent = {"messaging.system.name", "messaging.operation.name", "messaging.destination.name"}
    assert labels["messaging.client.sent.messages"] == {frozenset(sent), frozenset({*sent, "error.type"})}
    assert labels["bep.channel.state"] == {frozenset({"state"})}
    assert labels["bep.channel.messages.ignored"] == {frozenset({"reason"})}
    assert rig.by("messaging.client.sent.messages", "messaging.destination.name").keys() == {"inbox.zalo"}
    assert rig.state() == ["READY"]
    assert rig.sent()[None] == 1


def test_given_a_start_then_the_counters_are_zero_and_the_times_are_missing(rig: Rig):
    """2.7. Risk: the first failure goes uncounted, or a reader that never polled seems to have read."""
    assert rig.sent() == {None: 0, "QueueUnavailable": 0, "ValueError": 0}
    assert rig.ignored() == {"not_text": 0, "unreadable": 0, "no_time": 0}
    assert not rig.metrics().keys() & {
        "bep.channel.state",
        "bep.channel.last_report.time",
        "bep.channel.last_read.time",
    }


@pytest.mark.parametrize(("window", "seconds"), [(timedelta(hours=1), 3600), (timedelta(0), 0)])
def test_given_a_backfill_time_then_it_is_the_reading_window_in_seconds(window: timedelta, seconds: int):
    """1.5. Risk: the time left is worked out from a window the reader does not use. 0 means no limit."""
    assert Rig(window).value("bep.channel.reading_window") == seconds


# --- state, last report and last read -------------------------------------------------------------------------------


@pytest.mark.parametrize("state", [s for s in ReaderStatus if s is not ReaderStatus.READY])
def test_given_a_poll_that_cannot_read_then_it_reports_and_the_last_read_stays_old(rig: Rig, state: ReaderStatus):
    """1.2, 1.5. Risk: a logged-out reader polls every 2 seconds and looks as if it works."""
    reader = rig.reader(ready(), PollResult(state))
    reader.run_once()
    rig.clock.now += 60
    reader.run_once()

    assert rig.state() == [state.value]
    assert rig.value("bep.channel.last_report.time") == START + 60
    assert rig.value("bep.channel.last_read.time") == START


def test_given_a_reader_that_crashes_then_the_state_is_browser_failed_as_in_the_log(rig: Rig):
    """1.5. Risk: the last number sent says READY after the reader has died."""

    class Refusing(RecordingQueue):
        def publish(self, queue: str, event: dict) -> None:
            raise ValueError("refused")

    reader = rig.reader(ready(message()), queue=Refusing())
    reader.start()
    assert reader.finished.wait(5)

    assert rig.state() == ["BROWSER_FAILED"]
    assert rig.sent() == {None: 0, "QueueUnavailable": 0, "ValueError": 1}


# --- the queue is out of reach --------------------------------------------------------------------------------------


def test_given_the_queue_is_out_of_reach_when_it_comes_back_then_each_try_counts_and_one_message_is_passed_on(rig: Rig):
    """2.1, 1.5. Risk: an outage shows only once it is over, or one message counts as three."""
    during: list[tuple[list[str], float | None, float | None]] = []

    def wait(seconds: float) -> bool:
        during.append((rig.state(), rig.value("bep.channel.last_report.time"), rig.value("bep.channel.last_read.time")))
        rig.clock.now += 60
        return False

    rig.reader(ready(message()), queue=RecordingQueue(fail_first=2), wait=wait).run_once()

    # it still reports, so nobody restarts it for nothing, but it reads no chat
    assert during == [(["WAITING_FOR_QUEUE"], START, START), (["WAITING_FOR_QUEUE"], START + 60, START)]
    assert rig.sent() == {None: 1, "QueueUnavailable": 2, "ValueError": 0}
    assert rig.state() == ["READY"]


def test_given_a_stop_while_the_queue_is_out_of_reach_then_no_message_counts_as_passed_on(rig: Rig):
    """2.1. Risk: a message that never reached the queue is counted as passed on."""
    with pytest.raises(PublishAborted):
        rig.reader(ready(message()), queue=RecordingQueue(fail_first=9), wait=lambda seconds: True).run_once()
    assert rig.sent() == {None: 0, "QueueUnavailable": 1, "ValueError": 0}
    assert rig.state() == ["WAITING_FOR_QUEUE"]


# --- messages not passed on -----------------------------------------------------------------------------------------


def test_given_bubbles_that_cannot_be_passed_on_when_polled_then_the_adapter_says_which_and_why():
    """2.8. Risk: a customer sends a photo of an order, and nothing shows that the reader saw it."""
    result = make(
        page(
            [
                raw("1_u1", 1000),
                raw("2_u1", 2000, kind="image", text="[image]"),
                raw("3_u1", 3000, text=""),
                raw("h4", 0, sent_at_ms=0),
                raw("5_u1", 0, sent_at_ms=10**18),
            ]
        )
    ).poll()

    assert [m.key for m in result.messages] == ["g1/1_u1"]
    assert {m.key: m.reason for m in result.ignored} == {
        "g1/2_u1": IgnoredReason.NOT_TEXT,
        "g1/3_u1": IgnoredReason.NOT_TEXT,
        "g1/h4": IgnoredReason.NO_TIME,
        "g1/5_u1": IgnoredReason.UNREADABLE,
    }


def test_given_a_message_seen_on_every_poll_then_it_is_counted_as_ignored_once(rig: Rig):
    """2.8. Risk: one photo on the screen counts again every 2 seconds."""
    photo = IgnoredMessage("g1/2_u1", IgnoredReason.NOT_TEXT)
    reader = rig.reader(ready(message("no-conversation"), ignored=[photo]))
    for _ in range(3):
        reader.run_once()
    assert rig.ignored() == {"not_text": 1, "unreadable": 1, "no_time": 0}


def test_given_a_message_passed_on_when_it_is_recalled_in_zalo_then_it_is_not_counted_as_ignored(rig: Rig):
    """2.8. Risk: the same message counts as passed on and as not passed on."""
    recalled = IgnoredMessage("g1/1_u1", IgnoredReason.NOT_TEXT)
    reader = rig.reader(ready(message("g1/1_u1")), ready(ignored=[recalled]))
    reader.run_once()
    reader.run_once()
    assert rig.sent()[None] == 1 and rig.ignored()["not_text"] == 0


def test_given_an_ignored_message_when_it_can_be_read_later_then_it_is_still_published(rig: Rig):
    """Risk: counting a message makes the reader skip it for good, and an order is lost."""
    queue = RecordingQueue()
    unknown = IgnoredMessage("g1/1_u1", IgnoredReason.NO_TIME)
    reader = rig.reader(ready(ignored=[unknown]), ready(message("g1/1_u1")), queue=queue)
    reader.run_once()
    reader.run_once()
    assert [e["id"] for e in queue.on("inbox.zalo")] == ["g1/1_u1"]


# --- privacy, a missing collector, wiring ---------------------------------------------------------------------------


def test_given_a_customers_message_then_no_number_holds_its_words_names_or_keys(rig: Rig):
    """5.1. Risk: a label carries what a customer wrote, or who they are."""
    photo = IgnoredMessage("g1/2_u1", IgnoredReason.NOT_TEXT)
    rig.reader(ready(message(), ignored=[photo]), queue=RecordingQueue(fail_first=1)).run_once()
    labels = {str(v) for m in rig.metrics().values() for p in m.data.data_points for v in p.attributes.values()}
    for secret in (TEXT, CHAT, SENDER, "g1"):
        assert not [v for v in labels if secret in v]


def test_given_a_collector_that_cannot_be_reached_then_messages_are_still_published(monkeypatch: pytest.MonkeyPatch):
    """5.2. Risk: the shop reads no orders because monitoring is down."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")  # nothing listens there
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TIMEOUT", "1")
    queue = RecordingQueue()
    with telemetry() as tel:
        numbers = ChannelNumbers(tel.meter, timedelta(hours=1))
        polls = Polls(ready(message()))
        ZaloReader(
            CountedQueue(queue, numbers), polls, Browser(), poll_interval_seconds=0, telemetry=tel, numbers=numbers
        ).run_once()
    assert len(queue.on("inbox.zalo")) == 1


def test_given_the_app_runs_then_its_queue_and_its_reader_move_the_same_numbers(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
):
    """Risk: every part is tested alone, and `main` never connects them."""

    def post(self: requests.Session, url: str, **kwargs: Any) -> requests.Response:
        response = requests.Response()
        response.status_code = 201
        return response

    def create_reader(queue, config, qr_store, tel, numbers):  # the real one opens a browser
        polls = Polls(ready(message()), PollResult(ReaderStatus.BROWSER_FAILED))
        return ZaloReader(queue, polls, Browser(), poll_interval_seconds=0, telemetry=tel, numbers=numbers)

    monkeypatch.setattr(requests.Session, "post", post)
    monkeypatch.setattr(zalo_reader.main, "create_reader", create_reader)
    monkeypatch.setattr(zalo_reader.main.signal, "signal", lambda *args: None)
    exporter = InMemoryMetricReader()
    rig.exporter, rig.meters = exporter, MeterProvider(metric_readers=[exporter])
    config = Config(ReaderConfig(backfill_time=timedelta(hours=2)), "http://supabase.test", "key")

    with pytest.raises(SystemExit):  # the browser cannot be opened again, so the reader gives up
        zalo_reader.main.run(config, Telemetry(NoOpTracer(), rig.meters.get_meter("zalo-reader")))

    assert rig.sent()[None] == 1
    assert rig.state() == ["BROWSER_FAILED"]
    assert rig.value("bep.channel.reading_window") == 7200


def test_given_an_error_from_the_queue_then_the_counting_queue_passes_it_on(rig: Rig):
    """Risk: counting a failure hides it, so nothing is tried again."""
    with pytest.raises(QueueUnavailable):
        CountedQueue(RecordingQueue(fail_first=1), rig.numbers).publish("inbox.zalo", {})

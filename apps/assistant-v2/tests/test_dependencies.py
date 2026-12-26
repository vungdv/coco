"""The checks of what the Assistant depends on (ADR-0032), each a fake system. What each real check asks is tested with
its adapter."""

import threading
import time
from collections.abc import Callable

import httpx2
import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from assistant import dependencies
from assistant.adapters.event_queue import EventQueueClient
from assistant.adapters.order_book import OrderBookClient
from assistant.dependencies import Dependencies
from assistant.failures import Unavailable


class System:
    """Does this when it is checked, and counts the checks."""

    def __init__(self, does: Callable[[], object] = lambda: None) -> None:
        self.checks = 0
        self._does = does

    def check(self) -> None:
        self.checks += 1
        self._does()


def fails(error: Exception) -> System:
    def fail() -> None:
        raise error

    return System(fail)


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_every_system_that_answers_has_no_problem() -> None:
    """Given systems that all answer, when the results are read, then each is there by its name with nothing wrong:
    protects the start log and the monitoring from a system that was left out."""
    found = Dependencies({"event_queue": System(), "order_book": System(), "model": System()}).results()

    assert dict(found) == {"event_queue": None, "order_book": None, "model": None}


def test_results_are_kept_for_a_while_and_then_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given five readers at the same time, when they read the results, then the system is asked once; and once the
    results are old, it is asked again: protects Supabase and the model from a monitor that asks often, and the
    reader from an old answer."""
    system = System(lambda: time.sleep(0.05))
    checked = Dependencies({"model": system})
    readers = [threading.Thread(target=checked.results) for _ in range(5)]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join()
    assert system.checks == 1

    monkeypatch.setattr(dependencies, "KEPT_SECONDS", -1)
    checked.results()

    assert system.checks == 2


def test_a_check_is_not_counted_with_the_calls_of_the_work() -> None:
    """Given the real clients with a meter, when both are checked, then no call is counted: protects the time per step
    and the failed calls on the dashboard from a monitor that asks every few seconds (monitoring 3.3)."""
    reader = InMemoryMetricReader()
    meter = MeterProvider(metric_readers=[reader]).get_meter("assistant")
    answer = httpx2.Response(200, json={"depth": 0, "orders": []})
    http = httpx2.Client(transport=httpx2.MockTransport(lambda request: answer))
    queue = EventQueueClient("http://supabase.test", "key", http=http, meter=meter)
    book = OrderBookClient("http://supabase.test", "key", http=http, meter=meter)

    found = Dependencies({"event_queue": queue, "order_book": book}).results()

    assert dict(found) == {"event_queue": None, "order_book": None}
    assert reader.get_metrics_data() is None


# --- error conditions -------------------------------------------------------------------------------------------------


def test_one_system_that_is_down_hides_no_other() -> None:
    """Given one system down and one check that fails in a way nobody expected, when the results are read, then each
    has its own problem and the third is fine; the unexpected error shows only its type: protects the owner from
    mending the wrong system, and a key that an error quotes from the log (Q-SEC-4)."""
    systems = {
        "event_queue": fails(Unavailable("event queue depth: HTTP 503")),
        "order_book": fails(ValueError("bad header: secret-key")),
        "model": System(),
    }

    found = Dependencies(systems).results()

    assert dict(found) == {"event_queue": "event queue depth: HTTP 503", "order_book": "ValueError", "model": None}


def test_a_key_that_no_header_can_carry_is_a_result_and_is_not_shown() -> None:
    """Given an API key pasted with curly quotes, when the real queue client is checked, then the result is an error's
    type, without the key: protects against a start that ends with a traceback holding the key."""
    with EventQueueClient("http://supabase.test", "\u201csecret-key\u201d") as queue:
        found = Dependencies({"event_queue": queue}).results()

    assert dict(found) == {"event_queue": "UnicodeEncodeError"}


def test_a_check_that_hangs_does_not_hold_the_results(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given a check that hangs, as a name lookup can, when the results are read, then they come at the end of the
    round, that system has failed and the other has not, and an answer that comes later does not change them: protects
    the start and a monitor from waiting for one system without end."""
    monkeypatch.setattr(dependencies, "ROUND_SECONDS", 0.2)
    release, ended = threading.Event(), threading.Event()

    def hang() -> None:
        release.wait(10)
        ended.set()

    started = time.monotonic()
    found = Dependencies({"event_queue": System(hang), "model": System()}).results()

    assert time.monotonic() - started < 5
    release.set()
    assert ended.wait(5)
    assert dict(found) == {"event_queue": "no result within 0.2 s", "model": None}


def test_the_end_of_the_block_ends_a_round_that_hangs() -> None:
    """Given a check that hangs and a reader waiting for it, when the `with` block ends, then the reader has its answer
    at once, with no results, and no system is asked after that: protects the stop of the Assistant from a system that
    hangs, and the monitoring from a system that looks down only because its client was closed."""
    asked, release = threading.Event(), threading.Event()

    def hang() -> None:
        asked.set()
        release.wait(20)

    system = System(hang)
    found: list[object] = []
    with Dependencies({"model": system}) as checked:
        reader = threading.Thread(target=lambda: found.append(checked.results()))
        reader.start()
        assert asked.wait(5)
    reader.join(2)
    release.set()

    assert found == [{}]
    assert checked.results() == {}
    assert system.checks == 1

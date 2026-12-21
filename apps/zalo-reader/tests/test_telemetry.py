"""Traces, metrics and logs go to a collector when one is configured, and never hold a customer's words or a secret."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from tests.fakes import RecordingQueue
from zalo_reader.adapter import PollResult
from zalo_reader.events import VN_TZ, Message, ReaderStatus
from zalo_reader.source import ZaloReader
from zalo_reader.telemetry import NOOP, Telemetry, telemetry
from zalo_reader.trace_context import trace_id

TEXT = "nhớ để ít cơm nhé"
SECRET = "sb-secret-key-1234"


@pytest.fixture
def collector(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, bytes]]:
    """A stand-in for the OpenTelemetry Collector: what it received, by path."""
    received: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received[self.path] = received.get(self.path, b"") + body
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
    yield received
    server.shutdown()
    server.server_close()


class OnePoll:
    def __init__(self, messages: list[Message]) -> None:
        self.result = PollResult(ReaderStatus.READY, messages)

    def poll(self) -> PollResult:
        return self.result


class FailingQueue(RecordingQueue):
    def publish(self, queue: str, event: dict) -> None:
        raise ConnectionResetError("reset")


def message() -> Message:
    return Message("g1/1_u1", "Shop", "An", False, TEXT, datetime(2026, 12, 21, 9, tzinfo=VN_TZ))


def poll_once(tel: Telemetry, queue: RecordingQueue | None = None) -> RecordingQueue:
    queue = queue or RecordingQueue()
    reader = ZaloReader(queue, OnePoll([message()]), object(), poll_interval_seconds=0, telemetry=tel)  # type: ignore[arg-type]
    reader.run_once()
    return queue


def test_given_a_collector_when_a_message_is_published_then_its_trace_metrics_and_log_arrive(
    collector: dict[str, bytes], caplog: pytest.LogCaptureFixture
) -> None:
    """Risk: a short run exits with its telemetry unsent, or the event's trace is not the one that is sent."""
    caplog.set_level(logging.INFO)
    with telemetry([SECRET]) as tel:
        queue = poll_once(tel)

    tid = bytes.fromhex(trace_id(queue.on("inbox.zalo")[0]["traceparent"]))
    assert tid in collector["/v1/traces"]  # the Assistant continues the trace that was sent
    for name in (b"zalo-reader", b"publish inbox.zalo", b"publish reader.state"):
        assert name in collector["/v1/traces"]
    for name in (b"zalo_reader.events.published", b"zalo_reader.publish.duration", b"zalo_reader.poll.duration"):
        assert name in collector["/v1/metrics"]
    assert b"event_put" in collector["/v1/logs"] and tid in collector["/v1/logs"]


def test_given_a_publish_that_fails_then_the_error_type_is_recorded_on_the_span_and_the_metric(
    collector: dict[str, bytes],
) -> None:
    """Risk: an outage of the queue shows as nothing at all, because only successes are counted."""
    with telemetry() as tel, pytest.raises(ConnectionResetError):
        poll_once(tel, FailingQueue())

    assert b"ConnectionResetError" in collector["/v1/traces"]
    assert b"error.type" in collector["/v1/metrics"] and b"ConnectionResetError" in collector["/v1/metrics"]


def test_the_customers_words_and_secrets_are_never_sent(
    collector: dict[str, bytes], caplog: pytest.LogCaptureFixture
) -> None:
    """Risk: message text, a chat's title or the API key leaves the computer in telemetry (Q-SEC-4, NFR-3)."""
    caplog.set_level(logging.INFO)
    with telemetry([SECRET]) as tel:
        poll_once(tel)
        logging.getLogger("zalo_reader").info("config key=%s", SECRET)

    sent = b"".join(collector.values())
    assert b"config key=" in sent
    for secret in (TEXT, "Shop", SECRET):
        assert secret.encode() not in sent


def test_given_no_collector_then_nothing_is_sent_and_events_still_carry_a_traceparent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Risk: a shop computer with no collector fails or logs errors on every export."""
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    with telemetry() as tel:
        assert tel is NOOP
        queue = poll_once(tel)

    assert trace_id(queue.on("inbox.zalo")[0]["traceparent"]) != "-"

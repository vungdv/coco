"""The state of each kind of input (preorder 8.3, 8.4, 9.7), as the worker finds and logs it. The queue, the model and
the handlers are the fakes of the worker's own tests."""

import json
from typing import Any

import pytest

from assistant.adapters.event_queue import QueueError
from assistant.failures import Unavailable
from assistant.handled import Handled
from assistant.pipeline import Pipeline
from tests.preorder_answer import preorder_answer
from tests.test_worker import SPOKEN, ZALO, FakeHandler, FakeQueue, model_down, model_says, run

MODEL_DOWN = Unavailable("model: no connection", "model.no_connection")
KEY_REFUSED = Unavailable("event queue consume: HTTP 401", "event_queue.http_401")
SUPABASE_DOWN = Unavailable("order book: HTTP 503", "order_book.http_503")


def states(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    out = capsys.readouterr().out
    assert "Mai" not in out and SPOKEN.data["transcript"] not in out
    return [line for line in map(json.loads, out.splitlines()) if line["event"] == "pipeline_state"]


def two_kinds(*voice_errors: Exception) -> dict[str, FakeHandler]:
    return {"voice": FakeHandler(intent="voice", errors=list(voice_errors)), "preorder": FakeHandler(intent="preorder")}


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_while_all_works_no_state_is_logged(capsys: pytest.CaptureFixture[str]) -> None:
    """Given everything working, when an event is handled, then no state is logged: protects the log from an "OK" that
    was never in doubt (ADR-0032)."""
    run(FakeQueue(SPOKEN), **two_kinds())

    assert states(capsys) == []


def test_an_outage_is_one_error_with_its_fix_and_its_end_is_logged(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a model that is down for three tries, when the worker runs, then one error names the kind of input, the
    state, the reason and the fix, and one more line says that it is over, both in the event's trace: protects the
    owner from an outage nobody is told of, and from the same error on every try."""
    run(FakeQueue(SPOKEN), model=model_down(MODEL_DOWN, times=3), **two_kinds())

    down, up = states(capsys)
    assert (down["level"], down["intent"], down["state"]) == ("ERROR", "voice", "MODEL_UNAVAILABLE")
    assert down["reason"] == "model: no connection" and "Ollama" in down["fix"]
    assert (up["level"], up["intent"], up["state"], up["before"]) == ("INFO", "voice", "OK", "MODEL_UNAVAILABLE")
    assert SPOKEN.traceparent is not None
    assert down["trace_id"] == up["trace_id"] == SPOKEN.traceparent.split("-")[1]


# --- error conditions -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (Unavailable("order book: HTTP 401", "order_book.http_401"), "API_KEY_REFUSED"),
        (SUPABASE_DOWN, "ORDER_SERVICE_UNAVAILABLE"),
        (MODEL_DOWN, "MODEL_UNAVAILABLE"),
        (Unavailable("model: key refused", "model.key_refused"), "MODEL_UNAVAILABLE"),
    ],
)
def test_each_outage_has_its_own_state(capsys: pytest.CaptureFixture[str], error: Exception, state: str) -> None:
    """Given a refused key, an order book or a model that is down, when an event fails, then the state names it
    (preorder 8.3): protects the owner from mending the wrong thing."""
    run(FakeQueue(SPOKEN), **two_kinds(error))

    assert [line["state"] for line in states(capsys)] == [state, "OK"]


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (KEY_REFUSED, "API_KEY_REFUSED"),
        (Unavailable("event queue consume: ConnectError", "event_queue.no_connection"), "ORDER_SERVICE_UNAVAILABLE"),
        (QueueError("event queue consume: HTTP 404"), "ORDER_SERVICE_UNAVAILABLE"),
    ],
)
def test_a_queue_that_gives_no_event_stops_every_kind(
    capsys: pytest.CaptureFixture[str], error: Exception, state: str
) -> None:
    """Given a queue that refuses the key or cannot be reached, when the worker asks for an event, then both kinds of
    input have that state, and both are OK once the queue answers, even with nothing waiting: protects against a
    revoked key that shows no state because no event was tried, and one that is shown all night after it is mended."""
    run(FakeQueue(consume=[error, error]), **two_kinds())

    assert [(line["intent"], line["state"]) for line in states(capsys)] == [
        ("voice", state),
        ("preorder", state),
        ("voice", "OK"),
        ("preorder", "OK"),
    ]


def test_a_failure_of_one_kind_is_not_the_other_kinds(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a spoken command that fails once and a Zalo message, when both are handled, then only the state of
    spoken commands changes: protects the owner from reading that Zalo orders stopped."""
    order = preorder_answer("record_order", op="add", qty=2, date=None)
    handlers = two_kinds()
    handlers["preorder"].errors.append(SUPABASE_DOWN)

    run(FakeQueue(ZALO), model=model_says(order), **handlers)

    assert {line["intent"] for line in states(capsys)} == {"preorder"}


def test_an_error_that_may_be_the_events_own_changes_no_state(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a handler that fails with an unknown error, when the event is tried again, then no state is logged
    (preorder 9.8): protects the owner from an outage that is only one odd message."""
    run(FakeQueue(SPOKEN), **two_kinds(KeyError("Mai")))

    assert states(capsys) == []


def test_an_event_that_came_too_late_does_not_end_an_outage(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a model that is down and a spoken command that is then past its deadline, when it is settled without the
    model, then the state stays: protects against "OK" while the model is still down."""
    handlers = two_kinds()
    voice = handlers["voice"]

    class LateOnTheSecondTry(FakeHandler):
        def too_late(self, event: Any) -> Handled | None:
            self.late, late = Handled("failed", "result_unknown"), self.late
            return late

    handlers["voice"] = LateOnTheSecondTry(intent=voice.intent)

    run(FakeQueue(SPOKEN), model=model_down(MODEL_DOWN, times=9), **handlers)

    assert [line["state"] for line in states(capsys)] == ["MODEL_UNAVAILABLE"]


def test_a_queue_that_is_back_does_not_hide_a_model_that_is_still_down(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a model that is down, when the queue goes down and comes back, then the state is the model's again:
    protects the owner from "OK" after only one of two outages ended."""
    pipeline = Pipeline(["voice"])
    pipeline.failed("voice", MODEL_DOWN)
    pipeline.queue_failed(KEY_REFUSED)
    assert pipeline.state("voice") == "API_KEY_REFUSED"

    pipeline.queue_answered()

    assert pipeline.state("voice") == "MODEL_UNAVAILABLE"

"""The voice channel (order-intake 2.design.md "Voice channel"): claim and ack as a channel of the intake queue.

Each test names the situation, the risk it protects against, and the order-intake criterion it verifies.
"""

from __future__ import annotations

import logging
from datetime import datetime

import pytest

from zalo_order_assistant.channels.voice import CHANNEL, ApiError, VoiceChannel
from zalo_order_assistant.contracts.voice_command import COMMAND_V1, Command, DayOrder, to_command, to_event
from zalo_order_assistant.events import VN_TZ, FailureKind
from zalo_order_assistant.intake_queue import DEAD_LETTER, IntakeEvent, Outcome, State
from zalo_order_assistant.intake_queue.testing import InMemoryIntakeQueue
from zalo_order_assistant.order_assistant.voice import given_up

CREATED = datetime(2026, 12, 13, 9, 12, tzinfo=VN_TZ)
ORDERS = (DayOrder("zalo:111", "Lê Hương", 7, False), DayOrder("", "Minh", 2, True))
TP = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
DONE = {"op": "set", "order_id": "o1", "customer_name": "Lê Hương", "quantity": 4, "delta": -3}


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


def command(cid: str = "c1", transcript: str = "Lê Hương, 4 suất") -> Command:
    return Command(cid, transcript, "2026-12-13", CREATED, ORDERS)


class Api:
    """The Voice Command API: claims hand out the commands in order; acks are recorded or fail as told."""

    def __init__(self, *commands: Command, finish: object = True) -> None:
        self.commands, self.claims, self.finished, self.finish_with = list(commands), [], [], finish

    def claim(self, traceparent):
        self.claims.append(traceparent)
        return self.commands.pop(0) if self.commands else None

    def finish(self, command_id, status, result, traceparent):
        self.finished.append((command_id, status, result, traceparent))
        answer = self.finish_with.pop(0) if isinstance(self.finish_with, list) else self.finish_with
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def rig():
    clock = Clock()
    q = InMemoryIntakeQueue(max_attempts=3, clock=clock)
    return clock, q


def channel(q, api, clock) -> VoiceChannel:
    return VoiceChannel(q, api, given_up=given_up, clock=clock, lease_seconds=120, ack_reserve_seconds=15)


def settle(q, cid="c1", outcome=None):
    rec = q.take()
    assert rec is not None and rec.id == cid
    q.settle(CHANNEL, cid, outcome or Outcome("done", "", "o1", DONE))


# --- the envelope ---------------------------------------------------------------------------------------------------


def test_given_a_command_then_the_event_carries_the_voice_attributes_and_the_deadline():
    """Risk: the event loses part of the claim, or the source names a restaurant the key does not (3.1)."""
    e = to_event(command(), TP, 1_000_105.0)
    assert (e.id, e.source, e.type, e.time, e.subject, e.traceparent) == (
        "c1",
        "/channels/voice",
        COMMAND_V1,
        CREATED,
        None,
        TP,
    )
    assert e.channel == CHANNEL
    assert e.data["deadline"] == 1_000_105.0 and e.data["delivery_date"] == "2026-12-13"
    assert to_command(e) == (command(), 1_000_105.0)


@pytest.mark.parametrize(
    "event",
    [
        IntakeEvent(id="c1", source="/channels/voice", type="intake.voice.other.v1", time=CREATED, data={}),
        IntakeEvent(id="c1", source="/channels/voice", type=COMMAND_V1, time=CREATED, data={"transcript": "x"}),
        IntakeEvent(id="c1", source="/channels/voice", type=COMMAND_V1, time=None, data={}),
    ],
)
def test_given_an_event_that_is_not_a_voice_command_then_unwrapping_refuses_it(event):
    """Risk: a malformed event is handled with made-up values instead of failing (3.1)."""
    with pytest.raises(ValueError):
        to_command(event)


# --- claim ----------------------------------------------------------------------------------------------------------


def test_given_a_claimed_command_then_it_is_put_once_with_the_claims_trace_and_a_deadline_inside_the_lease(rig):
    """Risk: the command is lost between claim and queue, or its deadline lets the lease run out first (3.1, 3.2)."""
    clock, q = rig
    api = Api(command())
    rec = channel(q, api, clock).claim()
    assert rec is not None and rec.state is State.QUEUED
    stored = q.get(CHANNEL, "c1")
    assert stored.event.traceparent == api.claims[0]
    assert stored.event.data["deadline"] == clock.t + 120 - 15


def test_given_nothing_to_claim_then_nothing_is_put(rig):
    clock, q = rig
    assert channel(q, Api(), clock).claim() is None
    assert q.stats() == {}


@pytest.mark.parametrize("stage", ["queued", "processing", "settled"])
def test_given_a_voice_event_not_closed_then_the_channel_claims_nothing_new(rig, stage):
    """Risk: a second command is claimed while one is held, and its lease runs out in the queue (3.5)."""
    clock, q = rig
    api = Api(command(), command("c2"))
    ch = channel(q, api, clock)
    ch.claim()
    if stage != "queued":
        q.take()
    if stage == "settled":
        q.settle(CHANNEL, "c1", Outcome("done", "", "o1", DONE))
    assert ch.holding() and ch.claim() is None
    assert len(api.claims) == 1


def test_given_the_held_event_is_closed_then_the_next_command_is_claimed(rig):
    """Risk: back-pressure never lets go, and commands stay "not picked up" (3.5)."""
    clock, q = rig
    api = Api(command(), command("c2"))
    ch = channel(q, api, clock)
    ch.claim()
    settle(q)
    ch.ack_next()
    assert not ch.holding() and ch.claim().id == "c2"


# --- ack ------------------------------------------------------------------------------------------------------------


def test_given_a_settled_event_when_acked_then_the_board_gets_the_result_with_the_trace_and_the_event_closes(rig):
    """Risk: the chef never sees the result, or the result's names stay on disk after the ack (3.6, 2.3)."""
    clock, q = rig
    api = Api(command())
    ch = channel(q, api, clock)
    ch.claim()
    settle(q)
    assert ch.unacked() == 1
    ch.ack_next()
    assert api.finished == [("c1", "done", DONE, api.claims[0])]
    rec = q.get(CHANNEL, "c1")
    assert rec.state is State.CLOSED and rec.event.data is None and rec.outcome.result is None
    assert ch.unacked() == 0


def test_given_the_board_refuses_the_ack_then_it_is_dropped_and_the_event_closes(rig, caplog):
    """Risk: a command the chef dismissed, or another run finished, holds the voice channel for ever (7.6)."""
    clock, q = rig
    ch = channel(q, Api(command(), finish=False), clock)
    ch.claim()
    settle(q)
    ch.ack_next()
    assert q.get(CHANNEL, "c1").state is State.CLOSED and "voice_report_dropped" in caplog.text


def test_given_an_ack_that_keeps_failing_then_only_the_voice_channel_is_held_until_it_succeeds(rig):
    """Risk: a failing ack loses the result, claims more commands, or stops Zalo messages (3.7)."""
    clock, q = rig
    down = ApiError(FailureKind.SYSTEMIC, 503, "unavailable")
    api = Api(command(), command("c2"), finish=[down, down, True])
    ch = channel(q, api, clock)
    ch.claim()
    q.put(IntakeEvent(id="g1/1", source="/channels/zalo/g1", type="intake.zalo.test.v1", time=CREATED, data={}))
    settle(q)
    for _ in range(2):
        with pytest.raises(ApiError):
            ch.ack_next()
        assert q.get(CHANNEL, "c1").state is State.SETTLED and ch.holding() and ch.claim() is None
    assert q.take().id == "g1/1"  # a settled voice event does not hold the Zalo message
    ch.ack_next()
    assert q.get(CHANNEL, "c1").state is State.CLOSED and ch.claim().id == "c2"


def test_given_an_ack_the_board_rejects_as_invalid_then_it_is_logged_and_the_event_closes(rig, caplog):
    """Risk: a body the API rejects holds the voice channel for ever (7.5)."""
    clock, q = rig
    ch = channel(q, Api(command(), finish=ApiError(FailureKind.PERMANENT, 422, "rejected")), clock)
    ch.claim()
    settle(q)
    ch.ack_next()
    assert q.get(CHANNEL, "c1").state is State.CLOSED and "voice_report_failed" in caplog.text


OLD_API = ApiError(FailureKind.PERMANENT, 422, "invalid")  # a Voice Command API before 1.1.0
FALLBACK = {"error": "order_api_error", "detail": "result_unknown"}


def test_given_an_api_before_1_1_then_result_unknown_falls_back_to_a_plain_failure_the_board_shows(rig, caplog):
    """Risk: the Assistant is deployed before the voice-commands function, so a 422 leaves the chef on "working"
    until the lease gives the command out again (3.8)."""
    clock, q = rig
    api = Api(command(), finish=[OLD_API, True])
    ch = channel(q, api, clock)
    ch.claim()
    settle(q, outcome=Outcome("failed", "result_unknown", None, {"error": "result_unknown", "detail": "deadline"}))
    ch.ack_next()
    assert [f[2] for f in api.finished] == [{"error": "result_unknown", "detail": "deadline"}, FALLBACK]
    assert q.get(CHANNEL, "c1").state is State.CLOSED and "voice_result_unknown_refused" in caplog.text


def test_given_an_api_before_1_1_then_a_closed_duplicate_also_falls_back_to_a_plain_failure(rig):
    """Risk: a closed duplicate is refused 422 at every lease, and the board never hears (3.9)."""
    clock, q = rig
    api = Api(finish=[True, OLD_API, True])
    ch = channel(q, api, clock)
    ch.receive(command(), TP)
    settle(q)
    ch.ack_next()
    ch.receive(command(), TP)
    assert [f[2] for f in api.finished[1:]] == [{"error": "result_unknown", "detail": "answered before"}, FALLBACK]


def test_given_a_422_for_another_answer_then_there_is_no_fallback(rig):
    """Risk: the fallback hides a real bug in another answer by sending something else in its place."""
    clock, q = rig
    api = Api(command(), finish=[OLD_API, True])
    ch = channel(q, api, clock)
    ch.claim()
    settle(q)
    ch.ack_next()
    assert len(api.finished) == 1 and q.get(CHANNEL, "c1").state is State.CLOSED


@pytest.mark.parametrize(
    ("sent", "result"),
    [(False, {"error": "assistant_error", "detail": "model timeout"}), (True, {"error": "result_unknown"})],
)
def test_given_a_dead_lettered_event_then_the_ack_says_failed_or_result_unknown_if_a_line_was_sent(rig, sent, result):
    """Risk: the chef sees "failed" for a change that may be stored, or the command stays "working" (3.8)."""
    clock, q = rig
    api = Api(command())
    ch = channel(q, api, clock)
    ch.claim()
    for _ in range(3):
        q.take()
        if sent:
            q.mark_sent(CHANNEL, "c1", {"key": "c1"})
        q.release(CHANNEL, "c1", delay=0, count_attempt=True, reason="model timeout")
    assert q.get(CHANNEL, "c1").outcome.status == DEAD_LETTER
    ch.ack_next()
    assert api.finished[0][1:3] == ("failed", result)


def test_given_settled_events_redelivered_after_a_restart_then_each_is_acked_once(rig):
    """Risk: a crash between settle and ack leaves the command on "working" (3.6, 7.5)."""
    clock, q = rig
    api = Api(command())
    channel(q, api, clock).claim()
    settle(q)  # the first process settled, then died before its ack
    ch = channel(q, api, clock)  # the next process subscribes, then recovers
    assert q.recover().redelivered == 1
    ch.ack_next()
    assert [f[:2] for f in api.finished] == [("c1", "done")] and q.get(CHANNEL, "c1").state is State.CLOSED


# --- duplicates -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("stage", ["queued", "processing"])
def test_given_a_duplicate_of_an_open_event_then_nothing_new_is_put_and_nothing_is_acked(rig, stage):
    """Risk: a command the lease gave out again is handled twice (3.9)."""
    clock, q = rig
    api = Api()
    ch = channel(q, api, clock)
    ch.receive(command(), TP)
    if stage == "processing":
        q.take()
    rec = ch.receive(command(), "00-" + "c" * 32 + "-" + "d" * 16 + "-01")
    assert rec.state.value == stage and api.finished == [] and ch.unacked() == 0
    assert q.get(CHANNEL, "c1").event.traceparent == TP


def test_given_a_duplicate_of_a_settled_event_then_it_is_acked_again_with_the_stored_result(rig):
    """Risk: the board stays on "working" because the first ack was lost (3.9)."""
    clock, q = rig
    api = Api()
    q.put(to_event(command(), TP, clock.t + 105))
    settle(q)  # settled while no channel listened: its ack never went out
    ch = channel(q, api, clock)
    assert ch.unacked() == 0
    rec = ch.receive(command(), "00-" + "c" * 32 + "-" + "d" * 16 + "-01")
    assert rec.state is State.SETTLED and ch.unacked() == 1
    ch.ack_next()
    assert api.finished == [("c1", "done", DONE, TP)] and q.get(CHANNEL, "c1").state is State.CLOSED


def test_given_a_duplicate_of_a_closed_event_then_it_is_answered_result_unknown_once_and_not_handled_again(rig):
    """Risk: a command the board gives out again after its ack is handled twice, or stays on "working" (3.9)."""
    clock, q = rig
    api = Api()
    ch = channel(q, api, clock)
    ch.receive(command(), TP)
    settle(q)
    ch.ack_next()
    rec = ch.receive(command(), TP)
    assert rec.state is State.CLOSED and q.take() is None and ch.unacked() == 0
    assert api.finished[-1][:3] == ("c1", "failed", {"error": "result_unknown", "detail": "answered before"})


# --- logs -----------------------------------------------------------------------------------------------------------


def test_given_a_command_through_the_channel_then_its_logs_hold_no_transcript_or_name(rig, caplog):
    """Risk: a customer's name or the chef's words end up in a log file (8.2, Q-SEC-4)."""
    caplog.set_level(logging.DEBUG)
    clock, q = rig
    ch = channel(q, Api(command(transcript="Lê Hương huỷ đơn")), clock)
    ch.claim()
    settle(q)
    ch.ack_next()
    assert "event_put channel=voice id=c1" in caplog.text and "trace_id=" in caplog.text
    assert not any(s in caplog.text for s in ("Hương", "huỷ", "Minh"))

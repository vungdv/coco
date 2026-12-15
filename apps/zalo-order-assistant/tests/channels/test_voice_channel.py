"""The voice adapter (order-intake 2.design.md "Voice channel"): claim into `inbox.voice`, answer from `replies.voice`.

Each test names the situation, the risk it protects against, and the order-intake criterion it verifies.
"""

from __future__ import annotations

import logging
from datetime import datetime

import pytest

from zalo_order_assistant.channels.voice import ApiError, VoiceChannel
from zalo_order_assistant.contracts import outcome as outcome_event
from zalo_order_assistant.contracts.outcome import Outcome
from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.contracts.voice_command import Command, DayOrder
from zalo_order_assistant.events import VN_TZ, FailureKind
from zalo_order_assistant.intake_queue import CloudEvent
from zalo_order_assistant.intake_queue.testing import InMemoryEventQueue
from zalo_order_assistant.order_assistant.voice import given_up

INBOX, REPLIES, ZALO = "inbox.voice", "replies.voice", "inbox.zalo"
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
    return clock, InMemoryEventQueue(clock=clock)


def channel(q, api, clock) -> VoiceChannel:
    return VoiceChannel(q, api, clock=clock, lease_seconds=120, ack_reserve_seconds=15)


def settle(q, cid="c1", outcome=None):
    """The Order Assistant: take the command, and ack it with its outcome published for the board."""
    d = q.dequeue([INBOX])
    assert d is not None and d.event.id == cid
    out = outcome or Outcome(OutcomeStatus.DONE, "", "o1", DONE)
    q.ack(d, publish=[(REPLIES, outcome_event.to_event(d.event, "voice", out))])


# --- claim ----------------------------------------------------------------------------------------------------------


def test_given_a_claimed_command_then_it_is_enqueued_once_with_the_claims_trace_and_a_deadline_inside_the_lease(rig):
    """Risk: the command is lost between claim and queue, or its deadline lets the lease run out first (3.1, 3.2)."""
    clock, q = rig
    api = Api(command())
    assert channel(q, api, clock).claim() is True
    d = q.dequeue([INBOX])
    assert d.event.traceparent == api.claims[0] and d.event.replyto == REPLIES
    assert d.event.data["deadline"] == clock.t + 120 - 15


def test_given_nothing_to_claim_then_nothing_is_enqueued(rig):
    clock, q = rig
    assert channel(q, Api(), clock).claim() is False
    assert q.depth(INBOX) == 0


@pytest.mark.parametrize("stage", ["ready", "inflight", "reply"])
def test_given_a_voice_event_not_answered_then_the_channel_claims_nothing_new(rig, stage):
    """Risk: a second command is claimed while one is held, and its lease runs out in the queue (3.5)."""
    clock, q = rig
    api = Api(command(), command("c2"))
    ch = channel(q, api, clock)
    ch.claim()
    if stage == "inflight":
        q.dequeue([INBOX])
    if stage == "reply":
        settle(q)
    assert ch.holding() and ch.claim() is False
    assert len(api.claims) == 1


def test_given_the_held_command_is_answered_then_the_next_command_is_claimed(rig):
    """Risk: back-pressure never lets go, and commands stay "not picked up" (3.5)."""
    clock, q = rig
    api = Api(command(), command("c2"))
    ch = channel(q, api, clock)
    ch.claim()
    settle(q)
    assert ch.answer_next() is True
    assert not ch.holding() and ch.claim() is True and q.dequeue([INBOX]).event.id == "c2"


# --- answer ---------------------------------------------------------------------------------------------------------


def test_given_an_outcome_when_answered_then_the_board_gets_the_result_with_the_trace_and_the_reply_is_done(rig):
    """Risk: the chef never sees the result, or the result's names stay on disk after the answer (3.6, 2.3)."""
    clock, q = rig
    api = Api(command())
    ch = channel(q, api, clock)
    ch.claim()
    settle(q)
    assert q.depth(REPLIES) == 1
    assert ch.answer_next() is True
    assert api.finished == [("c1", "done", DONE, api.claims[0])]
    assert q.depth(REPLIES) == 0 and ch.answer_next() is False


def test_given_nothing_to_answer_then_answer_next_is_false(rig):
    clock, q = rig
    assert channel(q, Api(), clock).answer_next() is False


def test_given_the_board_refuses_the_answer_then_it_is_dropped_and_the_reply_is_done(rig, caplog):
    """Risk: a command the chef dismissed, or another run finished, holds the voice channel for ever (7.6)."""
    clock, q = rig
    ch = channel(q, Api(command(), finish=False), clock)
    ch.claim()
    settle(q)
    ch.answer_next()
    assert not ch.holding() and "voice_report_dropped" in caplog.text


def test_given_an_answer_that_keeps_failing_then_only_the_voice_channel_is_held_until_it_succeeds(rig):
    """Risk: a failing answer loses the result, claims more commands, or stops Zalo messages (3.7)."""
    clock, q = rig
    down = ApiError(FailureKind.SYSTEMIC, 503, "unavailable")
    api = Api(command(), command("c2"), finish=[down, down, True])
    ch = channel(q, api, clock)
    ch.claim()
    q.enqueue(ZALO, CloudEvent(id="g1/1", source="/channels/zalo/g1", type="intake.zalo.test.v1", time=CREATED))
    settle(q)
    for _ in range(2):
        with pytest.raises(ApiError):
            ch.answer_next()
        assert q.depth(REPLIES) == 1 and ch.holding() and ch.claim() is False
    assert q.dequeue([ZALO]).event.id == "g1/1"  # a waiting answer does not hold the Zalo message
    assert ch.answer_next() is True
    assert q.depth(REPLIES) == 0 and ch.claim() is True


def test_given_a_failed_answer_then_no_attempt_is_counted_against_it(rig):
    """Risk: an outage of the board gives the answer up, and the chef stays on "working" (3.7)."""
    clock, q = rig
    ch = channel(q, Api(command(), finish=[ApiError(FailureKind.SYSTEMIC, 503, "unavailable")] * 9 + [True]), clock)
    ch.claim()
    settle(q)
    for _ in range(9):
        with pytest.raises(ApiError):
            ch.answer_next()
    assert q.dequeue([REPLIES]).attempts == 0


def test_given_the_board_rejects_the_answer_as_invalid_then_it_is_logged_and_the_reply_is_done(rig, caplog):
    """Risk: a body the API rejects holds the voice channel for ever (7.5)."""
    clock, q = rig
    ch = channel(q, Api(command(), finish=ApiError(FailureKind.PERMANENT, 422, "rejected")), clock)
    ch.claim()
    settle(q)
    ch.answer_next()
    assert not ch.holding() and "voice_report_failed" in caplog.text


OLD_API = ApiError(FailureKind.PERMANENT, 422, "invalid")  # a Voice Command API before 1.1.0
FALLBACK = {"error": "order_api_error", "detail": "result_unknown"}


def test_given_an_api_before_1_1_then_result_unknown_falls_back_to_a_plain_failure_the_board_shows(rig, caplog):
    """Risk: the Assistant is deployed before the voice-commands function, so a 422 leaves the chef on "working"
    until the lease gives the command out again (3.8)."""
    clock, q = rig
    api = Api(command(), finish=[OLD_API, True])
    ch = channel(q, api, clock)
    ch.claim()
    settle(q, outcome=Outcome(OutcomeStatus.FAILED, "result_unknown", None, {"error": "result_unknown", "detail": "x"}))
    ch.answer_next()
    assert [f[2] for f in api.finished] == [{"error": "result_unknown", "detail": "x"}, FALLBACK]
    assert not ch.holding() and "voice_result_unknown_refused" in caplog.text


def test_given_an_api_before_1_1_then_a_duplicate_also_falls_back_to_a_plain_failure(rig):
    """Risk: a duplicate is refused 422 at every lease, and the board never hears (3.9)."""
    clock, q = rig
    api = Api(finish=[True, OLD_API, True])
    ch = channel(q, api, clock)
    ch.receive(command(), TP)
    settle(q)
    ch.answer_next()
    ch.receive(command(), TP)
    assert [f[2] for f in api.finished[1:]] == [{"error": "result_unknown", "detail": "answered before"}, FALLBACK]


def test_given_a_422_for_another_answer_then_there_is_no_fallback(rig):
    """Risk: the fallback hides a real bug in another answer by sending something else in its place."""
    clock, q = rig
    api = Api(command(), finish=[OLD_API, True])
    ch = channel(q, api, clock)
    ch.claim()
    settle(q)
    ch.answer_next()
    assert len(api.finished) == 1 and not ch.holding()


@pytest.mark.parametrize("sent", [False, True])
def test_given_a_given_up_command_then_the_board_is_told_failed_with_the_intents_answer(rig, sent):
    """Risk: the chef sees "failed" for a change that may be stored, or the command stays "working" (3.8)."""
    clock, q = rig
    api = Api(command())
    ch = channel(q, api, clock)
    ch.claim()
    answer = given_up(sent, "model timeout")
    settle(q, outcome=Outcome(OutcomeStatus.RETRY_CAP, "model timeout", None, answer))
    ch.answer_next()
    assert api.finished[0][1:3] == ("failed", answer)
    assert answer == ({"error": "result_unknown"} if sent else {"error": "assistant_error", "detail": "model timeout"})


def test_given_a_reply_in_flight_at_a_crash_then_the_next_start_answers_it(rig):
    """Risk: a crash between the outcome and the answer leaves the command on "working" (3.6, 7.5)."""
    clock, q = rig
    api = Api(command())
    channel(q, api, clock).claim()
    settle(q)
    assert q.dequeue([REPLIES]) is not None  # the first process took it, then died before its answer
    ch = channel(q, api, clock)
    assert q.recover() == 1
    assert ch.answer_next() is True
    assert [f[:2] for f in api.finished] == [("c1", "done")] and not ch.holding()


def test_given_a_reply_that_is_not_an_outcome_then_it_is_dropped_and_does_not_hold_the_channel(rig, caplog):
    """Risk: one malformed event holds the voice channel for ever."""
    clock, q = rig
    q.enqueue(REPLIES, CloudEvent(id="x", source="/assistant", type="other.v1"))
    ch = channel(q, Api(), clock)
    assert ch.answer_next() is True
    assert not ch.holding() and "voice_reply_invalid" in caplog.text


# --- duplicates -----------------------------------------------------------------------------------------------------


def test_given_a_command_the_board_gives_out_again_after_its_answer_then_it_is_answered_result_unknown_once(rig):
    """Risk: a command the board gives out again after its answer is handled twice, or stays on "working" (3.9)."""
    clock, q = rig
    api = Api()
    ch = channel(q, api, clock)
    ch.receive(command(), TP)
    settle(q)
    ch.answer_next()
    ch.receive(command(), TP)
    assert q.dequeue([INBOX]) is None and q.depth(INBOX) == 0 and not ch.holding()
    assert api.finished[-1][:3] == ("c1", "failed", {"error": "result_unknown", "detail": "answered before"})


# --- logs -----------------------------------------------------------------------------------------------------------


def test_given_a_command_through_the_channel_then_its_logs_hold_no_transcript_or_name(rig, caplog):
    """Risk: a customer's name or the chef's words end up in a log file (8.2, Q-SEC-4)."""
    caplog.set_level(logging.DEBUG)
    clock, q = rig
    ch = channel(q, Api(command(transcript="Lê Hương huỷ đơn")), clock)
    ch.claim()
    settle(q)
    ch.answer_next()
    assert "event_put channel=voice id=c1" in caplog.text and "trace_id=" in caplog.text
    assert not any(s in caplog.text for s in ("Hương", "huỷ", "Minh"))

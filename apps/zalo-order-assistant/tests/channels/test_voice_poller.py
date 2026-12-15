"""The voice channel's loop, `VoicePoller.run` (order-intake 2.design.md "Voice channel"), with the real channel and
queue, a fake Voice Command API and a fake wait. The test plays the Order Assistant: it acks what was claimed and
publishes its outcome to `replies.voice`. Each
test names the situation, the risk, and the criterion."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from zalo_order_assistant.channels.voice import ApiError, VoiceChannel, VoicePoller
from zalo_order_assistant.contracts import outcome as outcome_event
from zalo_order_assistant.contracts.outcome import Outcome
from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.contracts.voice_command import Command
from zalo_order_assistant.events import VN_TZ, FailureKind
from zalo_order_assistant.intake_queue.testing import InMemoryEventQueue
from zalo_order_assistant.shared.retry import RetryPolicy

POLL, HELD = 7.0, 3.0
INBOX, REPLIES = "inbox.voice", "replies.voice"
DOWN = ApiError(FailureKind.SYSTEMIC, 503, "unavailable")
REFUSED = ApiError(FailureKind.SYSTEMIC, 401, "unauthorized")


def command(cid="c1") -> Command:
    return Command(cid, "Lê Hương, 4 suất", "2026-12-14", datetime(2026, 12, 14, 9, tzinfo=VN_TZ))


class Api:
    """`claims` and `finishes` are answered in turn: a command, an error to raise, or nothing."""

    def __init__(self, *claims, finishes=()) -> None:
        self.claims, self.finishes, self.log = list(claims), list(finishes), []

    def claim(self, traceparent):
        self.log.append("claim")
        answer = self.claims.pop(0) if self.claims else None
        if isinstance(answer, Exception):
            raise answer
        return answer

    def finish(self, command_id, status, result, traceparent):
        self.log.append(f"ack {command_id}")
        answer = self.finishes.pop(0) if self.finishes else True
        if isinstance(answer, Exception):
            raise answer
        return answer


class Loop:
    """A poller whose waits are recorded, and end the run after `waits` of them. `during(n)` runs inside wait `n`."""

    def __init__(self, api: Api, *, waits: int, during=lambda n: None) -> None:
        self.api, self.limit, self.during = api, waits, during
        self.waited: list[float] = []
        self.states: list[str] = []
        self.q = InMemoryEventQueue()
        self.channel = VoiceChannel(self.q, api)
        self.poller = VoicePoller(
            self.channel,
            set_state=self.states.append,
            retry=RetryPolicy(base_seconds=1, max_seconds=4),
            poll_seconds=POLL,
            held_check_seconds=HELD,
            wait=self.wait,
        )

    def wait(self, seconds: float) -> bool:
        self.waited.append(seconds)
        self.during(len(self.waited))
        return len(self.waited) >= self.limit

    def settle(self, cid="c1") -> None:
        settle(self.q, cid)


def settle(q, cid="c1") -> None:
    """The Order Assistant: take the command, and ack it with its outcome for the board."""
    d = q.dequeue([INBOX])
    assert d.event.id == cid
    done = Outcome(OutcomeStatus.DONE, "", "o1", {"op": "add"})
    q.ack(d, publish=[(REPLIES, outcome_event.to_event(d.event, "voice", done))])


def test_given_an_answer_due_when_asked_to_stop_then_it_is_sent_before_the_loop_ends():
    """Risk: a clean stop leaves a handled command on "working" until the next start (3.6)."""
    loop = Loop(Api(), waits=1)
    loop.channel.receive(command(), "tp")
    loop.settle()
    loop.poller.stop()
    loop.poller.run()
    assert loop.api.log == ["ack c1"] and loop.q.depth(REPLIES) == 0


def test_given_a_command_held_then_nothing_more_is_claimed_and_the_loop_waits_for_its_outcome():
    """Risk: a second command is claimed while one is held, its lease running (3.5)."""
    loop = Loop(Api(command(), command("c2")), waits=3)
    loop.poller.run()
    assert loop.api.log == ["claim"] and loop.waited == [HELD, HELD, HELD]


def test_given_a_command_claimed_then_its_outcome_is_sent_before_the_next_claim():
    """Risk: an answer waits behind a claim, or two commands are held at once (3.5)."""
    loop = Loop(Api(command()), waits=2, during=lambda n: loop.settle() if n == 1 else None)
    loop.poller.run()
    assert loop.states == ["OK", "OK"]
    assert loop.api.log == ["claim", "ack c1", "claim"] and loop.waited == [HELD, POLL]


def test_given_nothing_to_claim_then_the_loop_waits_the_claim_interval_between_claims():
    """Risk: an idle voice channel calls the API without a pause, over the key's rate limit."""
    loop = Loop(Api(), waits=3)
    loop.poller.run()
    assert loop.waited == [POLL, POLL, POLL] and loop.api.log == ["claim"] * 3


def test_given_the_claim_fails_systemically_then_the_state_shows_it_and_it_is_retried_with_backoff():
    """Risk: an outage or a revoked key is invisible on the console, or hammered (6.3, 8.3)."""
    loop = Loop(Api(DOWN, DOWN, REFUSED, DOWN, command()), waits=5)
    loop.poller.run()
    assert loop.waited == [1, 2, 4, 4, HELD]
    assert loop.states == [
        "PUBLISHER_UNAVAILABLE",
        "PUBLISHER_UNAVAILABLE",
        "PUBLISHER_UNAUTHORIZED",
        "PUBLISHER_UNAVAILABLE",
        "OK",
    ]


def test_given_the_ack_fails_systemically_then_the_state_shows_it_and_it_is_retried_until_it_lands():
    """Risk: the chef stays on "working" and nothing on the console says why (3.7)."""
    loop = Loop(Api(finishes=[REFUSED, DOWN, True]), waits=3)
    loop.channel.receive(command(), "tp")
    loop.settle()
    loop.poller.run()
    assert loop.api.log[:3] == ["ack c1"] * 3 and loop.waited == [1, 2, POLL]
    assert loop.states == ["PUBLISHER_UNAUTHORIZED", "PUBLISHER_UNAVAILABLE", "OK"]


def test_given_a_claim_refused_for_good_then_it_is_logged_and_tried_again_at_the_next_interval(caplog):
    caplog.set_level(logging.ERROR)
    loop = Loop(Api(ApiError(FailureKind.PERMANENT, 422, "rejected")), waits=2)
    loop.poller.run()
    assert loop.waited == [POLL, POLL] and loop.api.log == ["claim", "claim"] and "voice_claim_failed" in caplog.text


def threaded(api: Api) -> tuple[VoicePoller, VoiceChannel, InMemoryEventQueue]:
    """The production waits, with intervals so long that only an event can end them."""
    q = InMemoryEventQueue()
    channel = VoiceChannel(q, api)
    return VoicePoller(channel, poll_seconds=60, held_check_seconds=60), channel, q


def until(condition, seconds: float = 2.0) -> bool:
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        threading.Event().wait(0.005)
    return condition()


def test_given_an_idle_loop_when_asked_to_stop_then_it_ends_at_once():
    """Risk: Ctrl+C waits out the claim interval, or leaves the thread running as the queue closes."""
    api = Api()
    poller, _, _ = threaded(api)
    poller.start()
    assert until(lambda: api.log == ["claim"])
    poller.stop(timeout=2)
    assert not poller._thread.is_alive()


def test_given_a_loop_waiting_for_an_outcome_when_it_arrives_then_it_is_acked_at_once():
    """Risk: the chef waits for the next check although the answer is ready."""
    api = Api(command())
    poller, _, q = threaded(api)
    poller.start()
    assert until(lambda: api.log == ["claim"] and q.depth(INBOX) == 1)
    settle(q)
    assert until(lambda: "ack c1" in api.log)
    poller.stop(timeout=2)
    assert not poller._thread.is_alive()


def test_given_a_loop_waiting_for_an_outcome_when_asked_to_stop_then_it_ends_within_a_moment():
    """Risk: Ctrl+C waits out the held check, and the thread is still running as the queue closes."""
    api = Api(command())
    poller, _, q = threaded(api)
    poller.start()
    assert until(lambda: q.depth(INBOX) == 1)
    started = time.monotonic()
    poller.stop(timeout=2)
    assert not poller._thread.is_alive() and time.monotonic() - started < 1

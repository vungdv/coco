"""The voice lane through the intake queue (order-intake 2.design.md "Voice handling", slice 2): the deadline under
the claim's lease, `result_unknown`, retries that wait in the queue, and the hold of one command at a time.

Driven through the voice channel and the Order Assistant (`rig.VoiceRig`) with fakes
for the Voice Command API, the model and the Order API, and a
fake clock that every wait and slow call advances. Each test names the situation, the risk, and the criterion.
"""

from __future__ import annotations

from datetime import datetime

from tests.order_assistant.voice_rig import VoiceRig
from zalo_order_assistant.channels.voice import ApiError
from zalo_order_assistant.contracts.outcome_status import OutcomeStatus
from zalo_order_assistant.contracts.voice_command import Command, DayOrder, to_event
from zalo_order_assistant.events import VN_TZ, FailureKind, Op, OrderPublished, PublishFailed
from zalo_order_assistant.intake_queue import CloudEvent
from zalo_order_assistant.intake_queue.testing import InMemoryEventQueue
from zalo_order_assistant.order_assistant.voice.types import Parsed
from zalo_order_assistant.shared.model_adapter import ModelTimeout, ModelUnavailable

CREATED = datetime(2026, 12, 13, 9, 12, tzinfo=VN_TZ)
ORDERS = (DayOrder("zalo:111", "Lê Hương", 7),)
TOTAL = Parsed("Lê Hương", "total", 4)
DOWN = PublishFailed("c1", FailureKind.SYSTEMIC, None, "ReadTimeout")  # sent; no answer came


class Clock:
    def __init__(self):
        self.t = 1_000_000.0
        self.on_wait = None

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        if self.on_wait:
            self.on_wait()
        self.t += seconds
        return False


def command(cid="c1"):
    return Command(cid, "Lê Hương, 4 suất", "2026-12-13", CREATED, ORDERS)


class Api:
    def __init__(self, *commands, finish=True):
        self.commands, self.claims, self.finished, self.finish_with = list(commands), 0, [], finish

    def claim(self, traceparent):
        self.claims += 1
        return self.commands.pop(0) if self.commands else None

    def finish(self, command_id, status, result, traceparent):
        self.finished.append((command_id, status, result))
        answer = self.finish_with.pop(0) if isinstance(self.finish_with, list) else self.finish_with
        if isinstance(answer, Exception):
            raise answer
        return answer


class Model:
    """Answers in turn; each answer may first take `seconds` of the fake clock."""

    def __init__(self, clock, *answers, seconds=0.0):
        self.clock, self.answers, self.seconds, self.timeouts = clock, list(answers), seconds, []

    def read(self, transcript, timeout=None):
        self.timeouts.append(timeout)
        self.clock.t += self.seconds
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


class Ledger:
    """The Order API: answers in turn, then stores the line; records each POST and its timeout."""

    def __init__(self, clock, *answers, seconds=0.0):
        self.clock, self.answers, self.seconds, self.sent, self.timeouts = clock, list(answers), seconds, [], []

    def publish_now(self, order, traceparent=None, *, timeout=None):
        self.sent.append(order)
        self.timeouts.append(timeout)
        self.clock.t += self.seconds
        a = self.answers.pop(0) if self.answers else "ok"
        if a != "ok":
            return a
        return OrderPublished(
            order.key,
            {
                "id": "o1",
                "customer_name": order.who,
                "quantity": order.qty or 0,
                "line": {"op": order.op.value, "quantity": order.qty or 0},
            },
        )


def lane(api, model, ledger, clock, queue=None, max_attempts=5):
    q = queue if queue is not None else InMemoryEventQueue(clock=clock)
    w = VoiceRig(api, model, ledger, max_attempts=max_attempts, wait=clock.sleep, queue=q, clock=clock)
    return w, q


# --- the deadline ---------------------------------------------------------------------------------------------------


def test_given_a_fresh_command_then_every_call_gets_at_most_the_time_left_before_the_deadline():
    """Risk: a call runs past the lease, so the board shows nothing and the command is given out again (3.2)."""
    clock = Clock()
    model, ledger = Model(clock, TOTAL, seconds=40), Ledger(clock)
    w, _ = lane(Api(command()), model, ledger, clock)
    w.run_once()
    assert model.timeouts == [105.0]  # 120 s lease less the 15 s kept for the ack
    assert ledger.timeouts == [65.0]  # what the model left


def test_given_the_model_stays_down_until_the_deadline_then_the_command_fails_and_nothing_was_sent():
    """Risk: a command waits for the model for ever and stays on "working" (3.2, 6.3)."""
    clock = Clock()
    ledger = Ledger(clock)
    api = Api(command(), command("c2"))
    w, _ = lane(api, Model(clock, ModelUnavailable("down")), ledger, clock)
    start = clock.t
    w.run_once()
    assert api.finished == [("c1", "failed", {"error": "assistant_error", "detail": "model unavailable"})]
    assert ledger.sent == [] and clock.t - start <= 105 and api.claims == 1


def test_given_a_post_whose_answer_never_came_until_the_deadline_then_the_result_is_unknown():
    """Risk: the chef is told "failed" for a change the ledger may have stored (3.8)."""
    clock = Clock()
    ledger = Ledger(clock, DOWN, DOWN, DOWN, DOWN, DOWN, DOWN, DOWN, seconds=10)
    api = Api(command())
    w, _ = lane(api, Model(clock, TOTAL), ledger, clock)
    w.run_once()
    assert api.finished == [("c1", "failed", {"error": "result_unknown", "detail": "publisher ReadTimeout"})]
    assert len(ledger.sent) >= 2 and {o.key for o in ledger.sent} == {"c1"}  # one key: at most one line


def test_given_a_command_taken_with_no_time_left_then_the_model_is_not_asked_and_the_board_hears_deadline():
    """Risk: a model call starts with less than a second left, runs past the deadline, and the ack misses the lease
    (3.2)."""
    clock = Clock()
    q = InMemoryEventQueue(clock=clock)
    q.enqueue(
        "inbox.voice", to_event(command(), "00-" + "a" * 32 + "-" + "b" * 16 + "-01", clock.t + 0.5)
    )  # e.g. found at a restart
    api, model, ledger = Api(), Model(clock, TOTAL), Ledger(clock)
    w, _ = lane(api, model, ledger, clock, queue=q)
    w.run_once()
    assert model.timeouts == [] and ledger.sent == []
    assert api.finished == [("c1", "failed", {"error": "assistant_error", "detail": "deadline"})]


def test_given_too_little_time_for_the_next_retry_then_the_command_is_settled_now_not_after_the_deadline():
    """Risk: a retry delay carries the command past its deadline (3.2)."""
    clock = Clock()
    model = Model(clock, ModelTimeout("t"), ModelTimeout("t"), TOTAL, seconds=50)
    api = Api(command())
    w, _ = lane(api, model, Ledger(clock), clock)
    w.run_once()
    assert api.finished == [("c1", "failed", {"error": "assistant_error", "detail": "model timeout"})]
    assert len(model.timeouts) == 2 and model.timeouts[1] < 105 - 50


# --- retries wait in the queue --------------------------------------------------------------------------------------


def test_given_a_retry_then_the_stored_line_is_sent_again_without_asking_the_model():
    """Risk: a second reading of the words sends a different line under the same key (7.1, 1.5)."""
    clock = Clock()
    model, ledger = Model(clock, TOTAL), Ledger(clock, PublishFailed("c1", FailureKind.SYSTEMIC, 503, "unavailable"))
    api = Api(command())
    w, _ = lane(api, model, ledger, clock)
    w.run_once()
    assert len(model.timeouts) == 1 and [o.op for o in ledger.sent] == [Op.SET, Op.SET]
    assert api.finished[0][1] == "done"


def test_given_the_order_service_is_down_for_several_tries_then_no_try_is_counted():
    """Risk: an outage of the order service spends the command's tries, so it is given up as `retry_cap` although
    nothing was wrong with it (6.3, 1.4)."""
    clock = Clock()
    down = PublishFailed("c1", FailureKind.SYSTEMIC, 503, "unavailable")
    api = Api(command())
    w, q = lane(api, Model(clock, TOTAL), Ledger(clock, down, down, down), clock, max_attempts=3)
    w.run_once()
    assert api.finished[0][:2] == ("c1", "done") and q.peek("inbox.voice", "c1").attempts == 0


def test_given_a_voice_command_waits_for_its_retry_then_no_zalo_event_is_taken():
    """Risk: a Zalo message uses up the voice command's deadline while it waits (3.4)."""
    clock = Clock()
    q = InMemoryEventQueue(clock=clock)
    q.enqueue("inbox.zalo", CloudEvent(id="g1/1", source="/channels/zalo/g1", type="intake.zalo.test.v1", time=CREATED))
    taken = []
    clock.on_wait = lambda: taken.append(q.dequeue(["inbox.voice", "inbox.zalo"]))
    w, _ = lane(Api(command()), Model(clock, ModelUnavailable("down"), TOTAL), Ledger(clock), clock, queue=q)
    w.run_once()
    assert taken and all(t is None for t in taken)
    assert q.dequeue(["inbox.voice", "inbox.zalo"]).event.id == "g1/1"  # once the command is answered, Zalo goes on


def test_given_the_model_keeps_timing_out_then_the_queue_dead_letters_it_and_the_board_hears_assistant_error():
    """Risk: a command that always times out is tried for ever (6.4, 1.4)."""
    clock = Clock()
    api = Api(command())
    w, q = lane(api, Model(clock, ModelTimeout("t")), Ledger(clock), clock, max_attempts=3)
    w.run_once()
    assert api.finished == [("c1", "failed", {"error": "assistant_error", "detail": "model timeout"})]
    assert q.peek("inbox.voice", "c1").state == "done"
    assert w.journal.rows[("voice", "c1")][0].outcome.status is OutcomeStatus.RETRY_CAP


def test_given_a_bug_while_handling_then_the_command_is_reported_failed_not_left_working():
    """Risk: an unexpected error leaves the chef on "working" (V9, 7.5)."""
    clock = Clock()

    class Broken(Ledger):
        def publish_now(self, order, traceparent=None, *, timeout=None):
            raise KeyError("bug")

    api = Api(command())
    w, _ = lane(api, Model(clock, KeyError("bug")), Broken(clock), clock)
    w.run_once()
    assert api.finished == [("c1", "failed", {"error": "assistant_error", "detail": "crash"})]  # nothing sent
    api2 = Api(command())
    w2, _ = lane(api2, Model(clock, TOTAL), Broken(clock), clock)
    w2.run_once()
    assert api2.finished == [("c1", "failed", {"error": "result_unknown", "detail": "crash"})]  # it was sent


# --- one command held at a time -------------------------------------------------------------------------------------


def test_given_an_ack_that_keeps_failing_then_no_new_command_is_claimed_until_it_succeeds():
    """Risk: commands pile up behind a lost ack, each with its lease running (3.5, 3.7)."""
    clock = Clock()
    down = ApiError(FailureKind.SYSTEMIC, 503, "unavailable")
    api = Api(command(), command("c2"), finish=[down, down, down, True, True])
    w, q = lane(api, Model(clock, TOTAL), Ledger(clock), clock)
    assert w.run_once() and api.claims == 1
    assert [f[0] for f in api.finished] == ["c1"] * 4 and q.depth("replies.voice") == 0
    assert w.run_once() and api.claims == 2 and api.finished[-1][:2] == ("c2", "done")


def test_given_a_clean_stop_during_a_slow_model_call_then_the_command_goes_back_with_no_try_counted():
    """Risk: stopping during a model call leaves the command `processing`, so the next start counts a try (1.3)."""
    import threading

    clock = Clock()
    release, entered = threading.Event(), threading.Event()

    class Slow(Model):
        def read(self, transcript, timeout=None):
            entered.set()
            release.wait(5)
            return TOTAL

    api, ledger = Api(command()), Ledger(clock)
    q = InMemoryEventQueue(clock=clock)
    w = VoiceRig(api, Slow(clock), ledger, queue=q, clock=clock)
    w.start()
    assert entered.wait(5)
    w.stop(timeout=0.05)
    rec = q.peek("inbox.voice", "c1")
    assert rec.state == "ready" and rec.attempts == 0
    release.set()
    w.worker_thread.join(5)
    assert not w.worker_thread.is_alive() and ledger.sent == [] and api.finished == []  # the late try was refused


def test_given_a_clean_stop_while_a_command_waits_for_its_retry_then_it_stays_queued_with_no_try_counted():
    """Risk: stopping the Assistant loses the command or spends one of its tries (1.3)."""
    clock = Clock()
    api = Api(command())
    q = InMemoryEventQueue(clock=clock)
    w = VoiceRig(api, Model(clock, ModelUnavailable("down")), Ledger(clock), wait=lambda _: True, queue=q, clock=clock)
    w.run()
    rec = q.peek("inbox.voice", "c1")
    assert rec.state == "ready" and rec.attempts == 0 and api.finished == []

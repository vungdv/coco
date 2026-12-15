"""The Order Assistant's rules for a Zalo message (order-intake 2.design.md, zalo-intake 2.design.md), with the
in-memory intake queue, the real Zalo channel, the real `zalo` intent (only its model call and reading are scripted)
and a fake Order API. AC-4, AC-6, AC-7, AC-23, AC-24, AC-25.

Messages go in through the Zalo channel, as the reader sends them; "closed" is the order the channel closed the
events in (today's ack), and `audit_rows` are the closed events that made no order (order-intake 2.1).
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime

import pytest

from zalo_order_assistant.channels.zalo import ZaloChannel
from zalo_order_assistant.events import (
    VN_TZ,
    FailureKind,
    Message,
    MessageReceived,
    Op,
    Order,
    OrderNotApplied,
    OrderPublished,
    PipelineState,
    PublishFailed,
    ReaderState,
    ReaderStatus,
)
from zalo_order_assistant.intake_queue import IntakeEvent, Outcome, State
from zalo_order_assistant.intake_queue.testing import InMemoryIntakeQueue
from zalo_order_assistant.order_assistant import OrderAssistant, Runner
from zalo_order_assistant.order_assistant.outcomes import not_an_order
from zalo_order_assistant.order_assistant.status import PipelineStatus
from zalo_order_assistant.order_assistant.zalo import ZaloIntent
from zalo_order_assistant.shared.model_adapter import ModelInvalid, ModelTimeout, ModelUnavailable

SENT = datetime(2026, 11, 23, 9, 0, tzinfo=VN_TZ)
SECRET_TEXT = "Mai đặt 2 phần, ship nhé 0901234567"
CONV = "g1"


def key(k: str) -> str:
    return f"{CONV}/{k}"


def short(k: str) -> str:
    return k.removeprefix(f"{CONV}/")


def msg(k: str, sender: str = "Mai", is_self: bool = False, text: str = SECRET_TEXT, sender_id: str = "") -> Message:
    return Message(key(k), "Bếp", sender, is_self, text, SENT, sender_id)


def order(full_key: str, op: Op = Op.ADD) -> Order:
    return Order(full_key, "Mai", None if op in (Op.CANCEL, Op.NOTE) else 2, "2026-11-24", SECRET_TEXT, SENT, op=op)


class Crash(BaseException):
    """The process dies here: nothing after it runs."""


class ScriptedIntent(ZaloIntent):
    """The real `zalo` intent, with what it reads from a message scripted per short key, one entry per try; the
    default is an order. Settlement, failure kinds, skips and logs are the real intent's."""

    ERRORS = {
        FailureKind.SYSTEMIC: ModelUnavailable,
        FailureKind.PER_MESSAGE: ModelTimeout,
        FailureKind.PERMANENT: ModelInvalid,
    }

    def __init__(self, status: PipelineStatus, **kwargs) -> None:
        super().__init__(None, status, **kwargs)  # type: ignore[arg-type]
        self.script: dict[str, list[object]] = {}
        self.calls: list[str] = []
        self.sender_ids: list[str] = []

    def guard(self, case):
        return None

    def ask(self, case, timeout):
        k = short(case.message.key)
        self.calls.append(k)
        self.sender_ids.append(case.message.sender_id)
        outcomes = self.script.get(k)
        out = outcomes.pop(0) if outcomes else "order"
        if out == "crash":
            raise Crash
        if callable(out):
            out = out()
        if isinstance(out, FailureKind):
            raise self.ERRORS[out]("boom")
        return out

    def check(self, case, answer):
        return not_an_order("receipt") if answer == "none" else answer

    def resolve(self, case, checked):
        return order(case.message.key, checked if isinstance(checked, Op) else Op.ADD)


class FakePublisher:
    def __init__(self) -> None:
        self.script: dict[str, list[object]] = {}
        self.calls: list[str] = []
        self.ops: list[Op] = []
        self.traceparents: list[str | None] = []
        self.default: object = 201

    def publish_now(self, o: Order, traceparent: str | None = None, *, timeout: float | None = None):
        self.calls.append(short(o.key))
        self.ops.append(o.op)
        self.traceparents.append(traceparent)
        outcomes = self.script.get(short(o.key))
        out = outcomes.pop(0) if outcomes else self.default
        if out in (200, 201):
            return OrderPublished(o.key, {"id": f"order-{short(o.key)}"})
        if out is None:
            return PublishFailed(o.key, FailureKind.SYSTEMIC, None, "ConnectionError")
        if out == "not_applied":
            return OrderNotApplied(o.key, "no_open_order")
        if out == "conflict":
            return PublishFailed(o.key, FailureKind.PERMANENT, 409, "idempotency_conflict")
        if out == "crash":
            raise Crash  # the answer never comes
        assert isinstance(out, int)
        kind = FailureKind.PERMANENT if out in (400, 405, 422) else FailureKind.SYSTEMIC
        return PublishFailed(o.key, kind, out)


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


class Rig:
    def __init__(self, max_attempts: int = 5, *, include_own_messages: bool = False, skip=()) -> None:
        self.clock = Clock()
        self.q = InMemoryIntakeQueue(max_attempts=max_attempts, clock=self.clock)
        self.closed: list[str] = []
        self.delays: list[float] = []
        self.status: list[str] = []
        self.board = PipelineStatus(lambda: self.queued, self.status.append, clock=self.clock)
        self.ext = ScriptedIntent(self.board, include_own_messages=include_own_messages)
        self.pub = FakePublisher()
        self.assistant = OrderAssistant(self.q, [self.ext], self.pub, skip=skip, clock=self.clock)
        self.runner = Runner(
            self.assistant,
            statuses=[self.board],
            on_reader=self.board.reader,
            tick_seconds=0.01,
            stop_timeout_seconds=0.05,
        )
        self.channel = ZaloChannel(self.q, self.runner)
        self.q.subscribe("zalo", lambda r: self.closed.append(short(r.id)))

    @property
    def queued(self) -> int:
        s = self.q.stats().get("zalo")
        return s.open if s else 0

    def receive(self, *messages: Message) -> None:
        for m in messages:
            self.channel.notify(MessageReceived(m))
        self.drain()

    def drain(self) -> None:
        while self.assistant.step():
            pass

    def fire(self) -> None:
        """Wait out the retry delay, and try what is due."""
        delay = self.assistant.due_in()
        assert delay is not None, "nothing waits for a retry"
        self.delays.append(delay)
        self.clock.t += delay
        self.drain()

    def run_in_thread(self) -> threading.Thread:
        t = threading.Thread(target=self.runner.run)
        t.start()
        return t

    def rec(self, k: str):
        return self.q.get("zalo", key(k))

    @property
    def audit_rows(self):
        rows = []
        for k in self.closed:
            o = self.rec(k).outcome
            if o.status != "done":
                rows.append((k, o.reason, o.status))
        return rows


@pytest.fixture
def rig() -> Rig:
    return Rig()


# --- main scenario --------------------------------------------------------------------------------------------------


def test_given_an_order_message_then_it_is_extracted_published_then_settled_done_and_closed(rig):
    """Risk: an order is closed before it is stored, or never closed."""
    rig.receive(msg("a"))
    assert rig.ext.calls == ["a"] and rig.pub.calls == ["a"] and rig.closed == ["a"]
    assert rig.rec("a").outcome == Outcome("done", "", "order-a") and rig.rec("a").state is State.CLOSED
    assert rig.audit_rows == [] and rig.queued == 0


def test_given_a_voice_command_in_the_queue_then_it_is_neither_read_as_zalo_nor_counted():
    """Risk: a voice command is read as a Zalo message, or `queued` mixes the two (order-intake 3.3). The intent comes
    from the event's source; with no `voice` intent here, the event is skipped."""
    rig = Rig(skip=("voice",))
    rig.q.put(IntakeEvent(id="c1", source="/channels/voice", type="intake.voice.command.v1", time=SENT, data={}))
    rig.receive(msg("a"))
    assert rig.ext.calls == ["a"] and rig.queued == 0 and rig.q.get("voice", "c1").state is State.QUEUED


def test_given_voice_off_and_a_voice_command_left_in_the_queue_then_zalo_messages_are_still_handled():
    """Risk: voice was turned off with a command still in the file, and Zalo intake stops silently behind it
    (order-intake 3.10)."""
    rig = Rig(skip=("voice",))
    rig.q.put(IntakeEvent(id="c1", source="/channels/voice", type="intake.voice.command.v1", time=SENT, data={}))
    rig.receive(msg("a"))
    assert rig.ext.calls == ["a"] and rig.closed == ["a"]
    assert rig.q.get("voice", "c1").state is State.QUEUED


def test_second_separate_message_makes_a_second_order_AC6(rig):
    rig.receive(msg("a"), msg("b"))
    assert rig.pub.calls == ["a", "b"] and rig.closed == ["a", "b"]


def test_given_a_message_when_published_then_the_line_was_stored_before_the_send(rig):
    """Risk: a crash after the POST leaves no stored line, so the retry asks the model again (mark_sent)."""
    rig.pub.default = "crash"
    with pytest.raises(Crash):
        rig.receive(msg("a"))
    rec = rig.rec("a")
    assert rec.state is State.PROCESSING and rec.sent and rec.line["key"] == key("a") and rec.line["qty"] == 2


def test_given_a_message_then_its_trace_reaches_the_publisher_and_the_settle_log_line(rig, caplog):
    """Risk: a line in the ledger cannot be traced back to the message that made it (AGENTS.md P3.1)."""
    with caplog.at_level(logging.INFO):
        rig.receive(msg("a"))
    tp = rig.rec("a").event.traceparent
    assert rig.pub.traceparents == [tp]
    line = next(r.getMessage() for r in caplog.records if "event_settled" in r.getMessage())
    assert f"trace_id={tp.split('-')[1]}" in line and "status=done" in line and "channel=zalo" in line
    assert "Mai" not in line and SECRET_TEXT not in line


def test_not_an_order_is_recorded_then_closed(rig):
    rig.ext.script["a"] = ["none"]
    rig.receive(msg("a"))
    assert rig.pub.calls == [] and rig.closed == ["a"]
    assert rig.audit_rows == [("a", "receipt", "not_an_order")]
    assert rig.rec("a").event.time == SENT  # the created time stays (order-intake 2.1)


def test_permanent_extract_failure_is_recorded_and_closed(rig):
    rig.ext.script["a"] = [FailureKind.PERMANENT]
    rig.receive(msg("a"), msg("b"))
    assert rig.closed == ["a", "b"] and rig.audit_rows == [("a", "extractor: invalid output: boom", "failed")]
    assert rig.assistant.due_in() is None


@pytest.mark.parametrize("status", [400, 405, 422])
def test_permanent_publish_failure_is_recorded_and_closed(rig, status):
    rig.pub.script["a"] = [status]
    rig.receive(msg("a"))
    assert rig.closed == ["a"] and rig.audit_rows == [("a", f"publisher {status}", "failed")]
    assert rig.board.state is PipelineState.OK


def test_change_with_no_open_order_is_recorded_not_applied_and_closed_AZ5_AZ6(rig, caplog):
    rig.ext.script["a"] = [Op.SET]
    rig.pub.script["a"] = ["not_applied"]
    with caplog.at_level(logging.WARNING):
        rig.receive(msg("a"), msg("b"))
    assert rig.pub.calls == ["a", "b"] and rig.closed == ["a", "b"]  # never retried, the queue moves on
    assert rig.audit_rows == [("a", "no_open_order", "not_applied")]
    assert rig.board.state is PipelineState.OK and rig.assistant.due_in() is None
    line = next(r.getMessage() for r in caplog.records if "order_not_applied" in r.getMessage())
    assert "op=set" in line and "date=2026-11-24" in line and SECRET_TEXT not in line


def test_note_is_published_and_closed_4_10(rig):
    rig.ext.script["a"] = [Op.NOTE]
    rig.receive(msg("a"))
    assert rig.pub.calls == ["a"] and rig.closed == ["a"] and rig.audit_rows == []


def test_note_with_no_open_order_is_recorded_not_applied_4_10(rig, caplog):
    rig.ext.script["a"] = [Op.NOTE]
    rig.pub.script["a"] = ["not_applied"]
    with caplog.at_level(logging.WARNING):
        rig.receive(msg("a"))
    assert rig.closed == ["a"] and rig.audit_rows == [("a", "no_open_order", "not_applied")]
    line = next(r.getMessage() for r in caplog.records if "order_not_applied" in r.getMessage())
    assert "op=note" in line and SECRET_TEXT not in line


def test_idempotency_conflict_is_a_permanent_failure_AZ11(rig):
    rig.pub.script["a"] = ["conflict"]
    rig.receive(msg("a"))
    assert rig.closed == ["a"] and rig.audit_rows == [("a", "publisher 409: idempotency_conflict", "failed")]


# --- retries and failures -------------------------------------------------------------------------------------------


def test_change_waits_behind_a_held_add_and_lands_after_it_AZ12(rig):
    rig.ext.script["b"] = [Op.REDUCE]
    rig.pub.script["a"] = [503, 201]
    rig.receive(msg("a"), msg("b"))
    assert rig.pub.calls == ["a"] and rig.closed == []  # Supabase down: the reduce is held too
    rig.fire()
    assert rig.pub.calls == ["a", "a", "b"] and rig.pub.ops[-1] is Op.REDUCE
    assert rig.closed == ["a", "b"]


def test_per_message_failure_retries_with_backoff_then_gives_up_at_cap_AC24(rig):
    rig.ext.script["a"] = [FailureKind.PER_MESSAGE] * 10
    rig.receive(msg("a"), msg("b"))
    for n in range(1, 5):
        assert rig.closed == [] and rig.rec("a").attempts == n
        rig.fire()
    assert rig.ext.calls == ["a"] * 5 + ["b"]
    assert rig.delays == [2, 4, 8, 16]
    assert rig.closed == ["a", "b"]  # the next message is processed after the cap
    assert rig.audit_rows == [("a", "extractor: boom", "retry_cap")]
    assert rig.q.stats()["zalo"].dead_lettered == 1


def test_per_message_failure_that_recovers_is_not_recorded(rig):
    rig.ext.script["a"] = [FailureKind.PER_MESSAGE, "order"]
    rig.receive(msg("a"))
    rig.fire()
    assert rig.closed == ["a"] and rig.audit_rows == []


def test_newer_messages_are_held_behind_a_retry(rig):
    rig.ext.script["a"] = [FailureKind.PER_MESSAGE, "order"]
    rig.receive(msg("a"), msg("b"), msg("c"))
    assert rig.ext.calls == ["a"] and rig.closed == []
    rig.drain()  # nothing is due yet: the queue keeps b and c behind a
    assert rig.ext.calls == ["a"]
    rig.fire()
    assert rig.ext.calls == ["a", "a", "b", "c"] and rig.closed == ["a", "b", "c"]


def test_systemic_extractor_failure_pauses_without_closing_or_counting(rig):
    rig.ext.script["a"] = [FailureKind.SYSTEMIC] * 8 + ["order"]
    rig.receive(msg("a"), msg("b"))
    assert rig.board.state is PipelineState.EXTRACTOR_UNAVAILABLE
    for _ in range(8):
        assert rig.closed == [] and rig.rec("a").attempts == 0
        rig.fire()
    assert rig.delays == [2, 4, 8, 16, 32, 60, 60, 60]  # capped, never gives up
    assert rig.closed == ["a", "b"] and rig.audit_rows == []
    assert rig.board.state is PipelineState.OK


def test_supabase_down_holds_then_saves_once_without_reextracting_AC7(rig):
    rig.pub.script["a"] = [503, None, 201]
    rig.receive(msg("a"))
    assert rig.board.state is PipelineState.PUBLISHER_UNAVAILABLE and rig.closed == []
    rig.fire()
    rig.fire()
    assert rig.pub.calls == ["a", "a", "a"] and rig.ext.calls == ["a"]
    assert rig.closed == ["a"] and rig.board.state is PipelineState.OK


@pytest.mark.parametrize("status", [401, 403])
def test_revoked_key_shows_unauthorized_closes_nothing_and_recovers_AC25(rig, status, caplog):
    rig.pub.default = status
    with caplog.at_level(logging.ERROR):
        rig.receive(msg("a"), msg("b"))
        for _ in range(7):  # more than MAX_ATTEMPTS: systemic failures are not counted
            rig.fire()
    assert rig.board.state is PipelineState.PUBLISHER_UNAUTHORIZED
    assert rig.closed == [] and rig.audit_rows == []
    assert any("PUBLISHER_UNAUTHORIZED" in r.getMessage() for r in caplog.records)
    assert any("pipeline=PUBLISHER_UNAUTHORIZED" in s for s in rig.status)
    rig.pub.default = 201  # key fixed
    rig.fire()
    assert rig.closed == ["a", "b"] and rig.board.state is PipelineState.OK
    assert rig.ext.calls == ["a", "b"]


def test_unauthorized_state_is_repeated_every_60s(rig, caplog):
    """Risk: a lasting failure scrolls away and the owner never sees it (zalo-intake 8.4)."""
    rig.pub.default = 401
    rig.receive(msg("a"))
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        rig.clock.t += 30
        rig.board.tick()
        assert not caplog.records
        rig.clock.t += 31
        rig.board.tick()
    assert "still" in caplog.records[0].getMessage()


def test_given_a_bug_while_reading_then_it_counts_a_try_and_the_message_is_not_lost(rig):
    """Risk: a crash on one message stops the Assistant or drops the order (zalo-intake 6.4)."""

    def bug():
        raise KeyError("bug")

    rig.ext.script["a"] = [bug, "order"]
    rig.receive(msg("a"))
    assert rig.rec("a").attempts == 1 and rig.closed == []
    rig.fire()
    assert rig.closed == ["a"] and rig.audit_rows == []


def test_given_a_bug_in_the_order_api_client_then_the_send_is_retried_without_counting_a_try(rig):
    """Risk: a crash while sending loses a line the model already read (zalo-intake 6.3)."""
    send = rig.pub.publish_now
    failures = [ZeroDivisionError()]

    def flaky(o, traceparent=None, *, timeout=None):
        if failures:
            raise failures.pop()
        return send(o, traceparent)

    rig.pub.publish_now = flaky
    rig.receive(msg("a"))
    assert rig.board.state is PipelineState.PUBLISHER_UNAVAILABLE and rig.rec("a").attempts == 0
    rig.fire()
    assert rig.closed == ["a"] and rig.ext.calls == ["a"]


def test_given_an_outage_that_ended_then_the_next_one_starts_its_backoff_again(rig):
    """Risk: after one long outage every later hiccup waits the longest delay (zalo-intake 6.3)."""
    rig.pub.script = {"a": [503, 503, 503, 201], "b": [503, 201]}
    rig.receive(msg("a"), msg("b"))
    for _ in range(4):
        rig.fire()
    assert rig.delays == [2, 4, 8, 2] and rig.closed == ["a", "b"]


# --- duplicates, skips, status --------------------------------------------------------------------------------------


def test_duplicate_key_is_queued_once_AC4(rig):
    def read_again_while_handling():
        for m in (msg("a"), msg("a"), msg("b"), msg("b")):
            rig.channel.notify(MessageReceived(m))
        assert rig.queued == 2
        return "order"

    rig.ext.script["a"] = [read_again_while_handling]
    rig.receive(msg("a"))
    assert rig.pub.calls == ["a", "b"] and rig.closed == ["a", "b"]
    rig.receive(msg("a"))  # re-read after it was closed (restart, backfill): ignored
    assert rig.ext.calls == ["a", "b"]


def test_own_message_is_skipped_recorded_and_closed_AC23(rig):
    rig.receive(msg("a", sender="Chủ quán", is_self=True))
    assert rig.ext.calls == [] and rig.closed == ["a"]
    assert rig.audit_rows == [("a", "own message", "skipped")]


def test_own_message_is_processed_when_configured():
    r = Rig(include_own_messages=True)
    r.receive(msg("a", is_self=True))
    assert r.pub.calls == ["a"]


@pytest.mark.parametrize("sender", ["", "   "])
def test_nameless_sender_is_skipped(rig, sender):
    rig.receive(msg("a", sender=sender))
    assert rig.ext.calls == [] and rig.audit_rows == [("a", "no sender name", "skipped")]


def test_given_many_skipped_messages_then_they_are_settled_without_deep_recursion(rig):
    """Risk: a long backfill of own messages overflows the stack."""
    rig.receive(*[msg(str(i), is_self=True) for i in range(1500)])
    assert len(rig.closed) == 1500


def test_given_an_event_that_is_not_a_zalo_message_then_it_is_settled_failed(rig):
    """Risk: a malformed event blocks the queue for ever."""
    rig.q.put(IntakeEvent(id=key("x"), source="/channels/zalo/g1", type="intake.zalo.message.v1", data="junk"))
    rig.drain()
    assert rig.audit_rows == [("x", "invalid event", "failed")]


def test_status_line_counts_the_events_waiting_in_the_queue(rig):
    """Risk: the owner cannot see a backlog building up (zalo-intake 8.1)."""
    rig.pub.default = 503
    rig.receive(msg("a"), msg("b"), msg("c"))
    assert rig.status[-1] == "reader=STARTING pipeline=PUBLISHER_UNAVAILABLE queued=3"


def test_given_a_message_arriving_during_a_model_call_then_it_waits_its_turn(rig):
    """Risk: the channel handles a new message inside the call in progress (zalo-intake 6.6)."""
    calls_during = []

    def read_next_while_handling():
        rig.channel.notify(MessageReceived(msg("b")))
        calls_during.append(rig.ext.calls[:])
        return "order"

    rig.ext.script["a"] = [read_next_while_handling]
    rig.receive(msg("a"))
    assert calls_during == [["a"]] and rig.pub.calls == ["a", "b"]


# --- lifecycle ------------------------------------------------------------------------------------------------------


def blocked_call(rig):
    """Script message "a" so its model call blocks until `release` is set."""
    entered, release = threading.Event(), threading.Event()

    def block():
        entered.set()
        release.wait(5)
        return "order"

    rig.ext.script["a"] = [block]
    return entered, release


def test_reader_state_is_logged_and_fatal_state_stops(rig):
    rig.channel.notify(ReaderState(ReaderStatus.CHAT_NOT_FOUND))
    assert rig.board.reader_state is ReaderStatus.CHAT_NOT_FOUND and "reader=CHAT_NOT_FOUND" in rig.status[-1]
    t = rig.run_in_thread()
    rig.channel.notify(ReaderState(ReaderStatus.BROWSER_FAILED, fatal=True))
    t.join(2)
    assert not t.is_alive()


def test_given_a_running_assistant_then_a_new_message_is_handled_at_once(rig):
    """Risk: an idle Assistant leaves a message waiting until something else wakes it."""
    done = threading.Event()
    rig.q.subscribe("zalo", lambda _: done.set())
    t = rig.run_in_thread()
    rig.channel.notify(MessageReceived(msg("a")))
    assert done.wait(2)
    rig.runner.stop()
    t.join(2)
    assert not t.is_alive() and rig.pub.calls == ["a"]


def test_given_a_clean_stop_mid_event_then_it_goes_back_to_the_queue_with_no_attempt(rig):
    """Risk: stopping the Assistant loses the message in flight, uses up its attempts, or the late answer of the
    interrupted try is still written."""
    entered, release = blocked_call(rig)
    t = rig.run_in_thread()
    rig.channel.notify(MessageReceived(msg("a")))
    assert entered.wait(2)
    rig.runner.stop()
    t.join(2)
    assert not t.is_alive()
    assert rig.closed == [] and rig.rec("a").state is State.QUEUED and rig.rec("a").attempts == 0
    release.set()
    rig.runner.worker_thread.join(2)
    assert not rig.runner.worker_thread.is_alive() and rig.pub.calls == []
    assert rig.rec("a").state is State.QUEUED


def test_given_a_stop_while_a_retry_waits_then_it_returns_at_once_and_the_event_stays_queued(rig):
    rig.ext.script["a"] = [FailureKind.SYSTEMIC]
    rig.receive(msg("a"))
    rig.runner.stop()
    rig.runner.run()
    assert rig.rec("a").state is State.QUEUED and rig.ext.calls == ["a"]


def test_given_a_state_that_is_not_ok_while_running_then_it_is_logged_again_and_again(rig, caplog):
    """Risk: the runner stops repeating a lasting failure, and it scrolls off the console (zalo-intake 8.4)."""
    rig.board.repeat_seconds = 0
    rig.board.set(PipelineState.PUBLISHER_UNAUTHORIZED)
    caplog.set_level(logging.ERROR)
    t = rig.run_in_thread()
    repeated = threading.Event()
    for _ in range(200):
        if sum("still" in r.getMessage() for r in caplog.records) >= 2:
            repeated.set()
            break
        threading.Event().wait(0.01)
    rig.runner.stop()
    t.join(2)
    assert repeated.is_set() and not t.is_alive()


def test_given_an_error_no_intent_handles_then_run_raises_it_and_the_event_stays_processing(rig):
    """Risk: a broken queue or bug is swallowed and the Assistant runs on, doing nothing; or the event is lost."""

    def broken(channel, id, line):
        raise OSError("disk full")

    rig.q.mark_sent = broken
    rig.ext.crashed = lambda case, stage, sent, error: None
    rig.channel.notify(MessageReceived(msg("a")))
    with pytest.raises(OSError):
        rig.runner.run()
    assert rig.rec("a").state is State.PROCESSING


def test_message_text_is_never_logged_or_kept_after_close(rig, caplog):
    rig.ext.script = {"b": ["none"], "c": [FailureKind.PER_MESSAGE] * 5, "d": [FailureKind.PERMANENT]}
    rig.pub.script = {"a": [401, 201]}
    with caplog.at_level(logging.DEBUG):
        rig.receive(msg("a"), msg("b"), msg("c"), msg("d"), msg("e", is_self=True))
        for _ in range(5):
            rig.fire()
    assert rig.closed == ["a", "b", "c", "d", "e"]
    assert caplog.records and all(SECRET_TEXT not in r.getMessage() for r in caplog.records)
    for k in "abcde":
        rec = rig.rec(k)
        assert rec.event.data is None and rec.line is None and SECRET_TEXT not in repr(rec)


def test_given_a_sender_id_then_it_is_the_events_subject_and_the_customer_key(rig):
    """Risk: the customer of a line comes from the text instead of the sender's Zalo id (ADR-0019 rule 6)."""
    rig.ext.script["a"] = ["none"]
    rig.receive(msg("a", sender_id="42"))
    assert rig.rec("a").event.subject == "zalo:42" and rig.ext.sender_ids == ["42"]

"""Coordinator rules (zalo-intake 2.design.md, order-intake 2.design.md) with the in-memory intake queue, the real
Zalo channel and fake colleagues. AC-4, AC-6, AC-7, AC-23, AC-24, AC-25.

Messages go in through the Zalo channel, as the reader sends them; "closed" is the order the channel closed the
events in (today's ack), and `audit_rows` are the closed events that made no order (order-intake 2.1).
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime

import pytest

from zalo_order_assistant.channels.zalo import ZaloChannel
from zalo_order_assistant.coordinator import Coordinator
from zalo_order_assistant.events import (
    VN_TZ,
    EventQueued,
    ExtractFailed,
    FailureKind,
    Message,
    MessageReceived,
    NotAnOrder,
    Op,
    Order,
    OrderExtracted,
    OrderNotApplied,
    OrderPublished,
    PipelineState,
    PublishFailed,
    ReaderState,
    ReaderStatus,
    RetryDue,
)
from zalo_order_assistant.intake_queue import InMemoryIntakeQueue, IntakeEvent, Outcome, State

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


class FakeSource:
    def __init__(self) -> None:
        self.started = self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True


class FakeExtractor:
    """Answers synchronously by calling `notify` from inside `extract`, like a colleague on a fast worker."""

    def __init__(self, coord: Coordinator) -> None:
        self.coord = coord
        self.script: dict[str, list[object]] = {}  # short key -> outcomes, one per call; default: an order
        self.calls: list[str] = []

    def extract(self, m: Message) -> None:
        self.calls.append(short(m.key))
        outcomes = self.script.get(short(m.key))
        out = outcomes.pop(0) if outcomes else "order"
        if out == "order":
            self.coord.notify(OrderExtracted(order(m.key)))
        elif isinstance(out, Op):
            self.coord.notify(OrderExtracted(order(m.key, out)))
        elif out == "none":
            self.coord.notify(NotAnOrder(m.key, "receipt"))
        elif isinstance(out, FailureKind):
            self.coord.notify(ExtractFailed(m.key, out, "boom"))
        # "silent": no answer (still working)


class FakePublisher:
    def __init__(self, coord: Coordinator) -> None:
        self.coord = coord
        self.script: dict[str, list[object]] = {}
        self.calls: list[str] = []
        self.ops: list[Op] = []
        self.traceparents: list[str | None] = []
        self.default: object = 201

    def publish(self, o: Order, traceparent: str | None = None) -> None:
        self.calls.append(short(o.key))
        self.ops.append(o.op)
        self.traceparents.append(traceparent)
        outcomes = self.script.get(short(o.key))
        out = outcomes.pop(0) if outcomes else self.default
        if out in (200, 201):
            self.coord.notify(OrderPublished(o.key, {"id": f"order-{short(o.key)}"}))
        elif out is None:
            self.coord.notify(PublishFailed(o.key, FailureKind.SYSTEMIC, None, "ConnectionError"))
        elif out == "not_applied":
            self.coord.notify(OrderNotApplied(o.key, "no_open_order"))
        elif out == "conflict":
            self.coord.notify(PublishFailed(o.key, FailureKind.PERMANENT, 409, "idempotency_conflict"))
        elif out == "silent":
            pass  # the answer never comes
        else:
            assert isinstance(out, int)
            kind = FailureKind.PERMANENT if out in (400, 405, 422) else FailureKind.SYSTEMIC
            self.coord.notify(PublishFailed(o.key, kind, out))


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


class FakeScheduler:
    """Timers fire only when the test says so; firing one moves the clock on by its delay."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.timers: list[FakeTimer] = []

    def __call__(self, delay, fn):
        t = FakeTimer(delay, fn)
        self.timers.append(t)
        return t

    @property
    def delays(self) -> list[float]:
        return [t.delay for t in self.timers]

    def fire(self) -> None:
        live = [t for t in self.timers if not t.cancelled and not t.fired]
        assert live, "no timer pending"
        live[-1].fired = True
        self.clock.t += live[-1].delay
        live[-1].fn()


class FakeTimer:
    def __init__(self, delay, fn) -> None:
        self.delay, self.fn, self.cancelled, self.fired = delay, fn, False, False

    def cancel(self) -> None:
        self.cancelled = True


class Rig:
    def __init__(self, max_attempts: int = 5, **kw) -> None:
        self.clock = Clock()
        self.q = InMemoryIntakeQueue(max_attempts=max_attempts, clock=self.clock)
        self.closed: list[str] = []
        self.sched = FakeScheduler(self.clock)
        self.status: list[str] = []
        self.coord = Coordinator(self.q, schedule=self.sched, clock=self.clock, on_status=self.status.append, **kw)
        self.channel = ZaloChannel(self.q, self.coord)
        self.q.subscribe("zalo", lambda r: self.closed.append(short(r.id)))
        self.source = FakeSource()
        self.ext = FakeExtractor(self.coord)
        self.pub = FakePublisher(self.coord)
        self.coord.attach(self.source, self.ext, self.pub)

    def receive(self, *messages: Message) -> None:
        for m in messages:
            self.channel.notify(MessageReceived(m))
        self.drain()

    def drain(self) -> None:
        self.coord.drain()

    def fire(self) -> None:
        self.sched.fire()
        self.drain()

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
    assert rig.audit_rows == [] and rig.coord.queued == 0


def test_given_a_voice_command_in_the_queue_then_the_coordinator_never_takes_it_nor_counts_it(rig):
    """Risk: the Zalo consumer extracts a voice command as a Zalo message, or `queued` mixes the two (order-intake
    3.3)."""
    v = IntakeEvent(id="c1", source="/channels/voice", type="intake.voice.command.v1", time=SENT, data={})
    rig.q.put(v)
    rig.receive(msg("a"))
    assert rig.ext.calls == [] and rig.coord.queued == 1  # voice goes first; the Zalo message waits behind it
    rig.q.take("voice")
    rig.q.settle("voice", "c1", Outcome("done"))
    rig.coord.notify(EventQueued())  # what the idle tick does
    rig.drain()
    assert rig.ext.calls == ["a"] and rig.q.get("voice", "c1").state is State.SETTLED and rig.coord.queued == 0


def test_given_voice_off_and_a_voice_command_left_in_the_queue_then_zalo_messages_are_still_handled():
    """Risk: voice was turned off with a command still in the file, and Zalo intake stops silently behind it
    (order-intake 3.10)."""
    rig = Rig(skip_channels=("voice",))
    rig.q.put(IntakeEvent(id="c1", source="/channels/voice", type="intake.voice.command.v1", time=SENT, data={}))
    rig.receive(msg("a"))
    assert rig.ext.calls == ["a"] and rig.closed == ["a"]
    assert rig.q.get("voice", "c1").state is State.QUEUED


def test_second_separate_message_makes_a_second_order_AC6(rig):
    rig.receive(msg("a"), msg("b"))
    assert rig.pub.calls == ["a", "b"] and rig.closed == ["a", "b"]


def test_given_a_message_when_published_then_the_line_was_stored_before_the_send(rig):
    """Risk: a crash after the POST leaves no stored line, so the retry asks the model again (mark_sent)."""
    rig.pub.default = "silent"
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
    assert rig.closed == ["a", "b"] and rig.audit_rows == [("a", "extractor: boom", "failed")]
    assert rig.sched.timers == []


@pytest.mark.parametrize("status", [400, 405, 422])
def test_permanent_publish_failure_is_recorded_and_closed(rig, status):
    rig.pub.script["a"] = [status]
    rig.receive(msg("a"))
    assert rig.closed == ["a"] and rig.audit_rows == [("a", f"publisher {status}", "failed")]
    assert rig.coord.pipeline_state is PipelineState.OK


def test_change_with_no_open_order_is_recorded_not_applied_and_closed_AZ5_AZ6(rig, caplog):
    rig.ext.script["a"] = [Op.SET]
    rig.pub.script["a"] = ["not_applied"]
    with caplog.at_level(logging.WARNING):
        rig.receive(msg("a"), msg("b"))
    assert rig.pub.calls == ["a", "b"] and rig.closed == ["a", "b"]  # never retried, the queue moves on
    assert rig.audit_rows == [("a", "no_open_order", "not_applied")]
    assert rig.coord.pipeline_state is PipelineState.OK and rig.sched.timers == []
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
    assert rig.sched.delays == [2, 4, 8, 16]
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
    assert rig.coord.pipeline_state is PipelineState.EXTRACTOR_UNAVAILABLE
    for _ in range(8):
        assert rig.closed == [] and rig.rec("a").attempts == 0
        rig.fire()
    assert rig.sched.delays == [2, 4, 8, 16, 32, 60, 60, 60]  # capped, never gives up
    assert rig.closed == ["a", "b"] and rig.audit_rows == []
    assert rig.coord.pipeline_state is PipelineState.OK


def test_supabase_down_holds_then_saves_once_without_reextracting_AC7(rig):
    rig.pub.script["a"] = [503, None, 201]
    rig.receive(msg("a"))
    assert rig.coord.pipeline_state is PipelineState.PUBLISHER_UNAVAILABLE and rig.closed == []
    rig.fire()
    rig.fire()
    assert rig.pub.calls == ["a", "a", "a"] and rig.ext.calls == ["a"]
    assert rig.closed == ["a"] and rig.coord.pipeline_state is PipelineState.OK


@pytest.mark.parametrize("status", [401, 403])
def test_revoked_key_shows_unauthorized_closes_nothing_and_recovers_AC25(rig, status, caplog):
    rig.pub.default = status
    with caplog.at_level(logging.ERROR):
        rig.receive(msg("a"), msg("b"))
        for _ in range(7):  # more than MAX_ATTEMPTS: systemic failures are not counted
            rig.fire()
    assert rig.coord.pipeline_state is PipelineState.PUBLISHER_UNAUTHORIZED
    assert rig.closed == [] and rig.audit_rows == []
    assert any("PUBLISHER_UNAUTHORIZED" in r.getMessage() for r in caplog.records)
    assert any("pipeline=PUBLISHER_UNAUTHORIZED" in s for s in rig.status)
    rig.pub.default = 201  # key fixed
    rig.fire()
    assert rig.closed == ["a", "b"] and rig.coord.pipeline_state is PipelineState.OK
    assert rig.ext.calls == ["a", "b"]


def test_unauthorized_state_is_repeated_every_60s(rig, caplog):
    rig.pub.default = 401
    rig.receive(msg("a"))
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        rig.clock.t += 30
        rig.coord._tick()
        assert not caplog.records
        rig.clock.t += 31
        rig.coord._tick()
    assert "still" in caplog.records[0].getMessage()


# --- duplicates, skips, status --------------------------------------------------------------------------------------


def test_duplicate_key_is_queued_once_AC4(rig):
    rig.ext.script["a"] = ["silent"]
    rig.receive(msg("a"), msg("a"), msg("b"), msg("b"))
    assert rig.coord.queued == 2
    rig.coord.notify(OrderExtracted(order(key("a"))))
    rig.drain()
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
    rig.coord.notify(RetryDue("x"))
    rig.drain()
    assert rig.audit_rows == [("x", "invalid event", "failed")]


def test_status_line_counts_the_events_waiting_in_the_queue(rig):
    """Risk: the owner cannot see a backlog building up (zalo-intake 8.1)."""
    rig.pub.default = 503
    rig.receive(msg("a"), msg("b"), msg("c"))
    assert rig.status[-1] == "reader=STARTING pipeline=PUBLISHER_UNAVAILABLE queued=3"


def test_notify_from_inside_a_command_does_not_reenter(rig):
    rig.receive(msg("a"))
    # The fake extractor called notify() inside extract(); the result was queued, not handled inline:
    assert rig.coord._inbox.empty()
    calls_during = []
    rig.ext.extract = lambda m: (rig.coord.notify(OrderExtracted(order(m.key))), calls_during.append(rig.pub.calls[:]))
    rig.receive(msg("b"))
    assert calls_during == [["a"]]  # publish of b had not run while extract(b) was still on the stack
    assert rig.pub.calls == ["a", "b"]


def test_stale_and_foreign_events_are_ignored(rig):
    rig.ext.script["a"] = ["silent"]
    rig.receive(msg("a"))
    rig.coord.notify(OrderPublished("zzz"))
    rig.coord.notify(NotAnOrder("zzz", "x"))
    rig.coord.notify(RetryDue(key("a")))  # not waiting for a retry
    rig.drain()
    assert rig.closed == [] and rig.coord.queued == 1 and rig.ext.calls == ["a"]


# --- lifecycle ------------------------------------------------------------------------------------------------------


def test_reader_state_is_logged_and_fatal_state_stops(rig):
    rig.channel.notify(ReaderState(ReaderStatus.CHAT_NOT_FOUND))
    rig.drain()
    assert rig.coord.reader_state is ReaderStatus.CHAT_NOT_FOUND and "reader=CHAT_NOT_FOUND" in rig.status[-1]
    t = threading.Thread(target=rig.coord.run)
    t.start()
    rig.channel.notify(ReaderState(ReaderStatus.BROWSER_FAILED, fatal=True))
    t.join(2)
    assert not t.is_alive() and rig.source.stopped


def test_given_a_clean_stop_mid_event_then_it_goes_back_to_the_queue_with_no_attempt(rig):
    """Risk: stopping the Assistant loses the message in flight, or uses up its attempts."""
    rig.ext.script["a"] = ["silent"]
    t = threading.Thread(target=rig.coord.run)
    t.start()
    rig.channel.notify(MessageReceived(msg("a")))
    for _ in range(200):
        if rig.ext.calls:
            break
        threading.Event().wait(0.01)
    rig.coord.stop()
    t.join(2)
    assert not t.is_alive() and rig.source.started and rig.source.stopped
    assert rig.closed == [] and rig.rec("a").state is State.QUEUED and rig.rec("a").attempts == 0


def test_shutdown_cancels_a_pending_retry(rig):
    rig.ext.script["a"] = [FailureKind.SYSTEMIC]
    rig.receive(msg("a"))
    rig.coord.stop()
    rig.coord.run()
    assert rig.sched.timers[0].cancelled
    assert rig.rec("a").state is State.QUEUED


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
    seen: list[str] = []
    rig.ext.extract = lambda m: (seen.append(m.sender_id), rig.coord.notify(NotAnOrder(m.key, "receipt")))
    rig.receive(msg("a", sender_id="42"))
    assert rig.rec("a").event.subject == "zalo:42" and seen == ["42"]

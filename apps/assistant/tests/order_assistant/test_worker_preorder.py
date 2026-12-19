"""The Order Assistant's rules for a Zalo message (order-intake 2.design.md, preorder 2.design.md), with the
in-memory event queue, the real Zalo adapter, the real `zalo` intent (only its model call and reading are scripted)
and a fake Order API. AC-4, AC-6, AC-7, AC-23, AC-24, AC-25.

Messages go in through the Zalo adapter, as the reader sends them; "closed" is the order the journal got the outcomes
in, and `audit_rows` are the outcomes that made no order (order-intake 2.1).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest

from assistant.contracts.outcome import Outcome
from assistant.contracts.outcome_status import OutcomeStatus
from assistant.events import (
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
from assistant.intake_queue import CloudEvent
from assistant.intake_queue.testing import InMemoryEventQueue
from assistant.journal import Journal, MemoryJournalStore
from assistant.order_assistant import ModelRequest, OrderAssistant, Runner
from assistant.order_assistant.outcomes import not_an_order
from assistant.order_assistant.preorder import PreorderIntent
from assistant.order_assistant.preorder.prompt import PREORDER_QUERY
from assistant.order_assistant.status import PipelineStatus
from assistant.shared.model_adapter import ModelInvalid, ModelTimeout, ModelUnavailable
from tests.zalo_side import ZaloChannel

SENT = datetime(2026, 11, 23, 9, 0, tzinfo=VN_TZ)
SECRET_TEXT = "Mai đặt 2 phần, ship nhé 0901234567"
CONV = "g1"


VOICE_EVENT = CloudEvent(id="c1", source="/channels/voice", type="intake.voice.command.v1", time=SENT, data={})


def key(k: str) -> str:
    return f"{CONV}/{k}"


def short(k: str) -> str:
    return k.removeprefix(f"{CONV}/")


def msg(k: str, sender: str = "Mai", is_self: bool = False, text: str = SECRET_TEXT, sender_id: str = "") -> Message:
    return Message(key(k), "Bếp", sender, is_self, text, SENT, sender_id)


def order(full_key: str, op: Op = Op.ADD) -> Order:
    qty = None if op in (Op.CANCEL, Op.NOTE) else 2
    fallback = Op.NOTE if op in (Op.REDUCE, Op.SET, Op.CANCEL) else None
    return Order(  # a customer's line
        full_key, "Mai", qty, "2026-11-24", SECRET_TEXT, SENT, op=op, opens_order=True, on_no_open_order=fallback
    )


class Crash(BaseException):
    """The process dies here: nothing after it runs."""


class ScriptedIntent(PreorderIntent):
    """The real `zalo` intent, with what it reads from a message scripted per short key, one entry per try; the
    default is an order. Settlement, failure kinds, skips and logs are the real intent's."""

    ERRORS = {
        FailureKind.SYSTEMIC: ModelUnavailable,
        FailureKind.PER_MESSAGE: ModelTimeout,
        FailureKind.PERMANENT: ModelInvalid,
    }

    def __init__(self, status: PipelineStatus, **kwargs) -> None:
        super().__init__(self, status, **kwargs)  # it is its own model: `ask` below
        self.script: dict[str, list[object]] = {}
        self.calls: list[str] = []
        self.sender_ids: list[str] = []

    def get_request(self, case):
        step = super().get_request(case)
        if isinstance(step, Outcome) and step.status == OutcomeStatus.SKIPPED:
            return step  # the real skips; the text checks are scripted away
        self.case = case
        return ModelRequest(PREORDER_QUERY, "", "")

    def ask(self, query, instructions, prompt, *, timeout=None):
        k = short(self.case.message.key)
        self.calls.append(k)
        self.sender_ids.append(self.case.message.sender_id)
        outcomes = self.script.get(k)
        out = outcomes.pop(0) if outcomes else "order"
        if out == "crash":
            raise Crash
        if callable(out):
            out = out()
        if isinstance(out, FailureKind):
            raise self.ERRORS[out]("boom")
        return out

    def plan(self, case, answer):
        if answer == "none":
            return not_an_order("receipt")
        return order(case.message.key, answer if isinstance(answer, Op) else Op.ADD)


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
        if out == "as_note":  # nothing open: the ledger took the caller's fallback
            line = {"op": o.on_no_open_order.value, "requested_op": o.op.value}
            return OrderPublished(o.key, {"id": f"order-{short(o.key)}", "line": line})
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


@dataclass(frozen=True)
class Rec:
    """What a test may look at on one event: where it is, its tries, and the event as it was published."""

    state: str  # ready | inflight | done
    attempts: int
    event: CloudEvent


class Rig:
    def __init__(self, max_attempts: int = 5, *, include_own_messages: bool = False) -> None:
        self.clock = Clock()
        self.q = InMemoryEventQueue()
        self.published: dict[str, CloudEvent] = {}
        self.waiting = False  # a retry's wait has begun: `drain` stops there, `fire` goes on
        publish = self.q.publish
        self.q.publish = lambda queue, event: (self.published.setdefault(event.id, event), publish(queue, event))[1]
        self.journal = MemoryJournalStore()
        self.delays: list[float] = []
        self.status: list[str] = []
        self.board = PipelineStatus(lambda: self.queued, self.status.append, clock=self.clock)
        self.ext = ScriptedIntent(self.board, include_own_messages=include_own_messages)
        self.pub = FakePublisher()
        self.assistant = OrderAssistant(
            [self.ext],
            self.pub,
            Journal(self.q, self.journal, clock=self.clock),
            max_attempts=max_attempts,
            clock=self.clock,
        )
        self.runner = Runner(
            self.q,
            self.assistant,
            statuses=[self.board],
            on_reader=self.board.reader,
            tick_seconds=0.01,
            sleep=self._wait,
        )
        self.channel = ZaloChannel(self.q)

    @property
    def queued(self) -> int:
        return self.q.depth("inbox.zalo")

    @property
    def closed(self) -> list[str]:
        """The keys of the outcomes the journal has, in the order they came."""
        return [short(k) for _, k in self.journal.rows]

    def outcome(self, k: str) -> Outcome:
        return self.journal.rows[("zalo", key(k))][0].outcome

    def _wait(self, seconds: float) -> None:
        """The runner's wait before a retry: the fake clock goes on by it."""
        self.delays.append(seconds)
        self.clock.t += seconds
        self.waiting = True

    @property
    def retry_waits(self) -> bool:
        return self.waiting and self.queued > 0

    def receive(self, *messages: Message) -> None:
        for m in messages:
            self.channel.notify(MessageReceived(m))
        self.drain()

    def drain(self) -> None:
        self.waiting = False
        while self.runner.step():
            if self.waiting:  # a try failed and its retry was waited for: stop there, as the delay did before
                break

    def fire(self) -> None:
        """Try what the retry put back."""
        assert self.waiting, "nothing waits for a retry"
        self.drain()

    def run_in_thread(self) -> threading.Thread:
        t = threading.Thread(target=self.runner.run)
        t.start()
        return t

    def rec(self, k: str) -> Rec:
        event = self.published[key(k)]
        held = any(e.id == key(k) for e in self.q.events("inbox.zalo"))
        state = ("inflight" if self.q.inflight("inbox.zalo") else "ready") if held else "done"
        return Rec(state, self.assistant.state.attempts((event.source, event.id)), event)

    @property
    def audit_rows(self):
        rows = []
        for k in self.closed:
            o = self.outcome(k)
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
    assert rig.outcome("a") == Outcome(OutcomeStatus.DONE, "", "order-a") and rig.rec("a").state == "done"
    assert rig.audit_rows == [] and rig.queued == 0


def test_given_a_voice_command_in_the_queue_then_it_is_neither_read_as_zalo_nor_counted():
    """Risk: a voice command is read as a Zalo message, or `queued` mixes the two (order-intake 3.3). The intent comes
    from the event's source; with no `voice` intent here, the event is skipped."""
    rig = Rig()
    rig.q.publish("inbox.voice", VOICE_EVENT)
    rig.receive(msg("a"))
    assert (
        rig.ext.calls == ["a"]
        and rig.queued == 0
        and rig.q.depth("inbox.voice") == 1
        and not rig.q.inflight("inbox.voice")
    )


def test_given_voice_off_and_a_voice_command_left_in_the_queue_then_zalo_messages_are_still_handled():
    """Risk: voice was turned off with a command still in the file, and Zalo intake stops silently behind it
    (order-intake 3.10)."""
    rig = Rig()
    rig.q.publish("inbox.voice", VOICE_EVENT)
    rig.receive(msg("a"))
    assert rig.ext.calls == ["a"] and rig.closed == ["a"]
    assert rig.q.depth("inbox.voice") == 1 and not rig.q.inflight("inbox.voice")


def test_second_separate_message_makes_a_second_order_AC6(rig):
    rig.receive(msg("a"), msg("b"))
    assert rig.pub.calls == ["a", "b"] and rig.closed == ["a", "b"]


def test_given_a_message_when_published_then_the_line_was_stored_before_the_send(rig):
    """Risk: a crash after the POST leaves no stored line, so the retry asks the model again (mark_sent)."""
    rig.pub.default = "crash"
    with pytest.raises(Crash):
        rig.receive(msg("a"))
    line = rig.assistant.state.load(("/channels/zalo/g1", key("a")))
    assert rig.rec("a").state == "inflight" and line["key"] == key("a") and line["qty"] == 2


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
    assert not rig.retry_waits


@pytest.mark.parametrize("status", [400, 405, 422])
def test_permanent_publish_failure_is_recorded_and_closed(rig, status):
    rig.pub.script["a"] = [status]
    rig.receive(msg("a"))
    assert rig.closed == ["a"] and rig.audit_rows == [("a", f"publisher {status}", "failed")]
    assert rig.board.state is PipelineState.OK


def test_change_with_no_open_order_is_stored_as_a_note_and_closed_AZ5_AZ6_2_6(rig, caplog):
    """Risk: a change with nothing open is lost (preorder 4.9, 2.6), or the queue stops behind it."""
    rig.ext.script["a"] = [Op.SET]
    rig.pub.script["a"] = ["as_note"]
    with caplog.at_level(logging.INFO):
        rig.receive(msg("a"), msg("b"))
    assert rig.pub.calls == ["a", "b"] and rig.closed == ["a", "b"]  # one request each, the queue moves on
    assert rig.pub.ops == [Op.SET, Op.ADD]
    assert rig.audit_rows == []  # done: the message is on the customer's order
    assert rig.board.state is PipelineState.OK and not rig.retry_waits
    line = next(r.getMessage() for r in caplog.records if "order_unclear" in r.getMessage())
    assert line == f"order_unclear key={key('a')} reason=no_open_order op=set" and SECRET_TEXT not in line


def test_note_is_published_and_closed_4_10(rig):
    rig.ext.script["a"] = [Op.NOTE]
    rig.receive(msg("a"))
    assert rig.pub.calls == ["a"] and rig.closed == ["a"] and rig.audit_rows == []


def test_note_the_ledger_did_not_apply_is_recorded_not_applied_and_not_sent_again_4_10(rig, caplog):
    """A Zalo note asks the ledger to open the order (2.6), so this is a ledger that refused anyway: no loop."""
    rig.ext.script["a"] = [Op.NOTE]
    rig.pub.script["a"] = ["not_applied"]
    with caplog.at_level(logging.WARNING):
        rig.receive(msg("a"))
    assert rig.pub.ops == [Op.NOTE] and rig.closed == ["a"]
    assert rig.audit_rows == [("a", "no_open_order", "not_applied")]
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


def test_per_message_failure_that_recovers_is_not_recorded(rig):
    rig.ext.script["a"] = [FailureKind.PER_MESSAGE, "order"]
    rig.receive(msg("a"))
    rig.fire()
    assert rig.closed == ["a"] and rig.audit_rows == []


def test_newer_messages_are_held_behind_a_retry(rig):
    rig.ext.script["a"] = [FailureKind.PER_MESSAGE, "order"]
    rig.receive(msg("a"), msg("b"), msg("c"))
    assert rig.ext.calls == ["a"] and rig.closed == []
    assert rig.retry_waits and rig.queued == 3  # the queue keeps b and c behind a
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
    """Risk: a lasting failure scrolls away and the owner never sees it (preorder 8.4)."""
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
    """Risk: a crash on one message stops the Assistant or drops the order (preorder 6.4)."""

    def bug():
        raise KeyError("bug")

    rig.ext.script["a"] = [bug, "order"]
    rig.receive(msg("a"))
    assert rig.rec("a").attempts == 1 and rig.closed == []
    rig.fire()
    assert rig.closed == ["a"] and rig.audit_rows == []


def test_given_a_bug_in_the_order_api_client_then_the_send_is_retried_without_counting_a_try(rig):
    """Risk: a crash while sending loses a line the model already read (preorder 6.3)."""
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
    """Risk: after one long outage every later hiccup waits the longest delay (preorder 6.3)."""
    rig.pub.script = {"a": [503, 503, 503, 201], "b": [503, 201]}
    rig.receive(msg("a"), msg("b"))
    for _ in range(4):
        rig.fire()
    assert rig.delays == [2, 4, 8, 2] and rig.closed == ["a", "b"]


# --- duplicates, skips, status --------------------------------------------------------------------------------------


def test_duplicate_key_is_published_and_handled_twice_AC4(rig):
    """The queue keeps no keys (ADR-0021): a message read again is handled again, and the ledger's idempotency key makes
    its second line a replay. Order inside the queue is kept."""

    def read_again_while_handling():
        for m in (msg("a"), msg("a"), msg("b"), msg("b")):
            rig.channel.notify(MessageReceived(m))
        assert rig.queued == 5  # the first "a" is still in flight
        return "order"

    rig.ext.script["a"] = [read_again_while_handling]
    rig.receive(msg("a"))
    assert rig.pub.calls == ["a", "a", "a", "b", "b"] and rig.closed == ["a", "b"]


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
    rig.q.publish(
        "inbox.zalo", CloudEvent(id=key("x"), source="/channels/zalo/g1", type="intake.zalo.message.v1", data="junk")
    )
    rig.drain()
    assert rig.audit_rows == [("x", "invalid event", "failed")]


def test_status_line_counts_the_events_waiting_in_the_queue(rig):
    """Risk: the owner cannot see a backlog building up (preorder 8.1)."""
    rig.pub.default = 503
    rig.receive(msg("a"), msg("b"), msg("c"))
    assert rig.status[-1] == "reader=STARTING pipeline=PUBLISHER_UNAVAILABLE queued=3"


def test_given_a_message_arriving_during_a_model_call_then_it_waits_its_turn(rig):
    """Risk: the channel handles a new message inside the call in progress (preorder 6.6)."""
    calls_during = []

    def read_next_while_handling():
        rig.channel.notify(MessageReceived(msg("b")))
        calls_during.append(rig.ext.calls[:])
        return "order"

    rig.ext.script["a"] = [read_next_while_handling]
    rig.receive(msg("a"))
    assert calls_during == [["a"]] and rig.pub.calls == ["a", "b"]


# --- lifecycle ------------------------------------------------------------------------------------------------------


def wait_for(condition, seconds: float = 2.0) -> bool:
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.005)
    return condition()


def blocked_call(rig):
    """Script message "a" so its model call blocks until `release` is set."""
    entered, release = threading.Event(), threading.Event()

    def block():
        entered.set()
        release.wait(5)
        return "order"

    rig.ext.script["a"] = [block]
    return entered, release


def test_given_a_reader_state_then_the_status_shows_it_and_the_event_is_acked(rig):
    """Risk: a reader that cannot read (login, chat) goes unseen at the console."""
    rig.channel.notify(ReaderState(ReaderStatus.CHAT_NOT_FOUND))
    assert rig.runner.watch()
    assert rig.board.reader_state is ReaderStatus.CHAT_NOT_FOUND and "reader=CHAT_NOT_FOUND" in rig.status[-1]
    assert rig.q.depth("reader.state") == 0


def test_given_a_fatal_reader_state_then_it_is_shown_and_the_assistant_keeps_handling_messages(rig):
    """Risk: a Zalo problem stops order handling, though nothing stops the Assistant from handling what is queued
    (preorder 8.5, ADR-0027)."""
    t = rig.run_in_thread()
    rig.channel.notify(ReaderState(ReaderStatus.BROWSER_FAILED, fatal=True))
    rig.channel.notify(MessageReceived(msg("a")))
    assert wait_for(lambda: rig.closed == ["a"])
    assert rig.board.reader_state is ReaderStatus.BROWSER_FAILED and t.is_alive()
    rig.runner.stop()
    t.join(2)
    assert not t.is_alive()


def test_given_messages_waiting_while_the_reader_state_is_fatal_then_they_are_still_handled(rig):
    """Risk: messages queued before the reader died wait until someone fixes Zalo."""
    rig.channel.notify(MessageReceived(msg("a")))
    rig.channel.notify(ReaderState(ReaderStatus.BROWSER_FAILED, fatal=True))
    assert rig.runner.watch() and rig.runner.step()
    assert rig.closed == ["a"]


def test_given_a_state_older_than_three_minutes_then_it_is_acked_and_not_shown(rig):
    """Risk: a state a stopped reader left in the queue shows as if it were now (preorder 8.6)."""
    rig.channel.notify(ReaderState(ReaderStatus.READY), at=datetime.now(VN_TZ) - timedelta(minutes=4))
    assert rig.runner.watch()
    assert rig.q.depth("reader.state") == 0 and rig.board.reader_state is None


def test_given_no_reader_state_for_three_minutes_then_the_status_shows_not_running(rig):
    """Risk: a reader that stopped goes unseen: the Assistant no longer stops with it, so this is the only sign."""
    rig.channel.notify(ReaderState(ReaderStatus.READY))
    rig.runner.watch()
    assert rig.board.reader_state is ReaderStatus.READY
    rig.clock.t += 179
    rig.board.tick()
    assert rig.board.reader_state is ReaderStatus.READY
    rig.clock.t += 2
    rig.board.tick()
    assert rig.board.reader_state is ReaderStatus.NOT_RUNNING and "reader=NOT_RUNNING" in rig.status[-1]


def test_given_a_not_running_reader_when_a_fresh_state_comes_then_the_status_shows_it_again(rig):
    rig.clock.t += 181
    rig.board.tick()
    rig.channel.notify(ReaderState(ReaderStatus.READY))
    rig.runner.watch()
    assert rig.board.reader_state is ReaderStatus.READY


def test_given_a_reader_state_event_that_is_malformed_then_it_is_acked_and_the_run_goes_on(rig):
    """Risk: one bad event in `reader.state` stops the status line for good."""
    rig.q.publish("reader.state", CloudEvent(id="x", source="/channels/zalo/reader", type="other"))
    assert rig.runner.watch()
    assert rig.q.depth("reader.state") == 0 and rig.board.reader_state is None


def test_given_a_running_assistant_then_a_new_message_is_handled_at_once(rig):
    """Risk: an idle Assistant leaves a message waiting until something else wakes it."""
    t = rig.run_in_thread()
    rig.channel.notify(MessageReceived(msg("a")))
    assert wait_for(lambda: rig.closed == ["a"])
    rig.runner.stop()
    t.join(2)
    assert not t.is_alive() and rig.pub.calls == ["a"]


def test_given_a_clean_stop_mid_event_then_the_try_finishes_and_no_other_event_is_taken(rig):
    """Risk: a stop loses the message in flight or pays for its model call twice, or the Assistant goes on to the next
    message (order-intake 1.3)."""
    entered, release = blocked_call(rig)
    rig.channel.notify(MessageReceived(msg("a")))
    rig.channel.notify(MessageReceived(msg("b")))
    t = rig.run_in_thread()
    assert entered.wait(2)
    rig.runner.stop()
    release.set()
    t.join(2)
    assert not t.is_alive()
    assert rig.closed == ["a"] and rig.pub.calls == ["a"]
    assert rig.rec("b").state == "ready" and rig.rec("b").attempts == 0


def test_given_a_stop_mid_event_when_the_try_fails_then_the_message_goes_back_without_a_wait(rig):
    """Risk: a stop waits out a minute of backoff after the try, or leaves the message in flight (order-intake 1.3)."""
    rig.ext.script["a"] = [lambda: (rig.runner.stop(), FailureKind.SYSTEMIC)[1]]
    rig.runner._sleep = rig.runner._wait  # the real wait
    rig.channel.notify(MessageReceived(msg("a")))
    started = time.monotonic()
    rig.runner.run()
    assert time.monotonic() - started < 1
    assert rig.rec("a").state == "ready" and rig.rec("a").attempts == 0 and rig.closed == []


def test_given_a_days_old_states_wait_then_a_message_is_handled_within_one_turn(rig):
    """Risk: the states that piled up while the Assistant was off hold the first orders up (ADR-0028)."""
    for _ in range(50):
        rig.channel.notify(ReaderState(ReaderStatus.READY), at=datetime.now(VN_TZ) - timedelta(hours=5))
    rig.channel.notify(MessageReceived(msg("a")))
    rig.runner.turn()
    assert rig.closed == ["a"] and 0 < rig.q.depth("reader.state") < 50


def test_given_older_states_still_wait_then_the_status_does_not_say_not_running_yet(rig):
    """Risk: the status says "not running" while a fresh state is still behind older ones (preorder 8.6)."""
    for _ in range(12):
        rig.channel.notify(ReaderState(ReaderStatus.READY), at=datetime.now(VN_TZ) - timedelta(hours=5))
    rig.channel.notify(ReaderState(ReaderStatus.READY))
    rig.clock.t += 200
    rig.runner.turn()
    assert rig.board.reader_state is None
    rig.runner.turn()
    assert rig.board.reader_state is ReaderStatus.READY and not any("NOT_RUNNING" in line for line in rig.status)


def test_given_slow_tries_in_a_row_then_the_reader_is_never_shown_as_not_running(rig):
    """Risk: one thread reads the states too seldom while every try is slow, and a working reader looks stopped."""
    rig.ext.script["a"] = [FailureKind.SYSTEMIC] * 8
    rig.channel.notify(MessageReceived(msg("a")))
    for _ in range(8):  # each turn takes up to the longest backoff, and the reader speaks every minute
        rig.channel.notify(ReaderState(ReaderStatus.READY))
        rig.channel.notify(ReaderState(ReaderStatus.READY))
        rig.clock.t += 50  # a model call and a POST that both run into their timeout
        rig.runner.turn()
    assert max(rig.delays) == 60 and rig.q.depth("reader.state") == 0
    assert not any("NOT_RUNNING" in line for line in rig.status)


def test_given_a_stop_while_a_retry_waits_then_it_returns_at_once_and_the_event_stays_queued(rig):
    rig.ext.script["a"] = [FailureKind.SYSTEMIC]
    rig.receive(msg("a"))
    rig.runner.stop()
    rig.runner.run()
    assert rig.rec("a").state == "ready" and rig.ext.calls == ["a"]


def test_given_a_state_that_is_not_ok_while_running_then_it_is_logged_again_and_again(rig, caplog):
    """Risk: the runner stops repeating a lasting failure, and it scrolls off the console (preorder 8.4)."""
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

    def broken(key, line):
        raise OSError("disk full")

    rig.assistant.state.save = broken
    rig.ext.crashed = lambda case, stage, sent, error: None
    rig.channel.notify(MessageReceived(msg("a")))
    with pytest.raises(OSError):
        rig.runner.run()
    assert rig.rec("a").state == "inflight"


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
        assert rig.assistant.state.load((rig.published[key(k)].source, key(k))) is None
    assert rig.q.depth("inbox.zalo") == 0  # the events, text included, are gone from the queue


def test_given_a_sender_id_then_it_is_the_events_subject_and_the_customer_key(rig):
    """Risk: the customer of a line comes from the text instead of the sender's Zalo id (ADR-0019 rule 6)."""
    rig.ext.script["a"] = ["none"]
    rig.receive(msg("a", sender_id="42"))
    assert rig.rec("a").event.subject == "zalo:42" and rig.ext.sender_ids == ["42"]

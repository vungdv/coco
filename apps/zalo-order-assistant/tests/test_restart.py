"""Crash and restart (order-intake 2.design.md "Attempts", "mark_sent"; zalo-intake 6.1, 6.2): the SQLite intake queue,
the real Zalo channel and Coordinator, a fake model and a fake ledger with the Order API's idempotency rule.

A "process" is a queue on the file, a Coordinator and a channel. An unclean exit abandons a process without stopping
it; the next process opens the same file and recovers. Every test checks that no second line is written and nothing
is lost.
"""

from __future__ import annotations

from datetime import datetime

from zalo_order_assistant.channels.zalo import ZaloChannel
from zalo_order_assistant.coordinator import Coordinator
from zalo_order_assistant.events import (
    VN_TZ,
    EventQueued,
    FailureKind,
    Message,
    MessageReceived,
    NotAnOrder,
    Order,
    OrderExtracted,
    OrderPublished,
    PublishFailed,
)
from zalo_order_assistant.intake_queue import INTERRUPTED, Outcome, SqliteIntakeQueue, State

SENT = datetime(2026, 12, 13, 9, 0, tzinfo=VN_TZ)
TEXT = "mai cho chị 2 phần SECRETMARK"


def msg(k: str) -> Message:
    return Message(f"g1/{k}", "Bếp", "Mai", False, TEXT, SENT, "42")


class Ledger:
    """The Order API's rule: one line per (source, external_id); a replay with the same content is 200, with other
    content 409 idempotency_conflict."""

    def __init__(self) -> None:
        self.lines: dict[tuple[str, str], tuple] = {}
        self.posts: list[tuple[str, int]] = []

    def post(self, o: Order) -> int:
        k, content = (o.source, o.key), (o.op, o.qty, o.date, o.message, o.placed_at, o.customer_id)
        status = 201 if k not in self.lines else (200 if self.lines[k] == content else 409)
        self.lines.setdefault(k, content)
        self.posts.append((o.key, status))
        return status


class Model:
    """Answers a different number on each call for the same message, so asking it twice shows as a conflict."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.silent: set[str] = set()
        self.not_orders: set[str] = set()

    def answer(self, coord: Coordinator, m: Message) -> None:
        self.calls.append(m.key)
        if m.key in self.silent:
            return  # still working when the process dies
        if m.key in self.not_orders:
            coord.notify(NotAnOrder(m.key, "receipt"))
            return
        qty = 1 + sum(1 for c in self.calls if c == m.key)
        coord.notify(OrderExtracted(Order(m.key, m.sender, qty, "2026-12-14", m.text, m.sent_at, "zalo:42")))


class Process:
    def __init__(self, path, model: Model, ledger: Ledger, *, max_attempts: int = 5, lose_answers=()) -> None:
        self.q = SqliteIntakeQueue(path, max_attempts=max_attempts)
        self.coord = Coordinator(self.q, schedule=lambda d, fn: _NoTimer())
        self.channel = ZaloChannel(self.q, self.coord)
        self.recovery = self.q.recover()
        self.model, self.ledger, self.lose_answers = model, ledger, set(lose_answers)
        process = self

        class Extractor:
            def extract(self, m: Message) -> None:
                model.answer(process.coord, m)

        class Publisher:
            def publish(self, o: Order, traceparent: str | None = None) -> None:
                status = ledger.post(o)
                if o.key in process.lose_answers:
                    return  # the line is written, but its answer never comes back
                if status in (200, 201):
                    process.coord.notify(OrderPublished(o.key))
                else:
                    process.coord.notify(PublishFailed(o.key, FailureKind.PERMANENT, status, "idempotency_conflict"))

        class Source:
            def start(self) -> None: ...
            def stop(self) -> None: ...

        self.coord.attach(Source(), Extractor(), Publisher())

    def read(self, *messages: Message) -> None:
        for m in messages:
            self.channel.notify(MessageReceived(m))
        self.coord.drain()

    def resume(self) -> None:
        self.coord.notify(EventQueued())  # the Coordinator looks at the queue
        self.coord.drain()

    def stop_cleanly(self) -> None:
        self.coord.stop()
        self.coord.run()
        self.q.shutdown()

    def state(self, k: str):
        return self.q.get("zalo", f"g1/{k}")


class _NoTimer:
    def cancel(self) -> None: ...


def one_line_each(ledger: Ledger, *keys: str) -> bool:
    return sorted(k for _s, k in ledger.lines) == sorted(f"g1/{k}" for k in keys) and all(
        s != 409 for _k, s in ledger.posts
    )


def test_given_an_unclean_exit_mid_event_when_restarted_then_it_is_handled_once_and_nothing_is_lost(tmp_path):
    """Risk: a crash while the model is thinking loses the message, or the next start writes it twice (1.1, 1.4)."""
    model, ledger = Model(), Ledger()
    model.silent.add("g1/a")
    p1 = Process(tmp_path / "intake.db", model, ledger)
    p1.read(msg("a"), msg("b"))
    assert p1.state("a").state is State.PROCESSING  # the power goes off here
    model.silent.clear()
    p2 = Process(tmp_path / "intake.db", model, ledger)
    assert p2.recovery.requeued == 1
    p2.resume()
    assert one_line_each(ledger, "a", "b")
    assert p2.state("a").attempts == 1 and p2.state("a").state is State.CLOSED
    assert p2.state("b").attempts == 0 and p2.state("b").outcome.status == "done"


def test_given_a_post_whose_answer_never_came_when_restarted_then_the_stored_line_is_re_sent_without_the_model(
    tmp_path,
):
    """Risk: the retry asks the model again, gets another number, and the ledger refuses it or writes a second line
    (1.5)."""
    model, ledger = Model(), Ledger()
    p1 = Process(tmp_path / "intake.db", model, ledger, lose_answers={"g1/a"})
    p1.read(msg("a"))
    assert ledger.posts == [("g1/a", 201)] and p1.state("a").sent  # written, answer lost, then a crash
    p2 = Process(tmp_path / "intake.db", model, ledger)
    p2.resume()
    assert ledger.posts == [("g1/a", 201), ("g1/a", 200)]  # the same line again: a replay
    assert model.calls == ["g1/a"]  # the model was asked once
    assert one_line_each(ledger, "a") and p2.state("a").outcome.status == "done"


def test_given_a_clean_stop_mid_event_when_restarted_then_no_attempt_is_counted(tmp_path):
    """Risk: stopping the Assistant during a long outage uses up attempts and gives good messages up (1.3)."""
    model, ledger = Model(), Ledger()
    model.silent.add("g1/a")
    p1 = Process(tmp_path / "intake.db", model, ledger)
    p1.read(msg("a"))
    p1.stop_cleanly()
    model.silent.clear()
    p2 = Process(tmp_path / "intake.db", model, ledger)
    assert p2.recovery.requeued == 0
    p2.resume()
    assert p2.state("a").attempts == 0 and one_line_each(ledger, "a")


def test_given_messages_already_handled_when_they_are_read_again_after_a_restart_then_nothing_is_sent(tmp_path):
    """Risk: the backfill after a restart re-sends every message of the last days (order-intake 1.2)."""
    model, ledger = Model(), Ledger()
    model.not_orders.add("g1/c")
    p1 = Process(tmp_path / "intake.db", model, ledger)
    p1.read(msg("a"), msg("b"), msg("c"))
    p1.stop_cleanly()
    posts, calls = list(ledger.posts), list(model.calls)
    p2 = Process(tmp_path / "intake.db", model, ledger)
    p2.read(msg("a"), msg("b"), msg("c"))
    assert ledger.posts == posts and model.calls == calls
    assert one_line_each(ledger, "a", "b")
    p2.q.shutdown()


def test_given_a_message_that_crashes_every_start_then_it_is_given_up_and_the_queue_moves_on(tmp_path):
    """Risk: one poison message stops the Assistant for ever (1.4)."""
    model, ledger = Model(), Ledger()
    model.silent.add("g1/a")
    p = Process(tmp_path / "intake.db", model, ledger, max_attempts=3)
    p.read(msg("a"), msg("b"))
    for _ in range(2):  # it crashes the process on every start
        p = Process(tmp_path / "intake.db", model, ledger, max_attempts=3)
        p.resume()
    p = Process(tmp_path / "intake.db", model, ledger, max_attempts=3)
    assert p.recovery.dead_lettered == 1
    p.resume()
    assert p.state("a").outcome == Outcome("retry_cap", INTERRUPTED)
    assert one_line_each(ledger, "b")


def test_given_every_event_closed_then_no_message_text_is_left_in_the_file(tmp_path):
    """Risk: customer messages pile up on the shop's disk (2.3, Q-SEC-10)."""
    model, ledger = Model(), Ledger()
    model.not_orders.add("g1/b")
    p = Process(tmp_path / "intake.db", model, ledger)
    p.read(msg("a"), msg("b"))
    p.stop_cleanly()
    assert b"SECRETMARK" not in (tmp_path / "intake.db").read_bytes()

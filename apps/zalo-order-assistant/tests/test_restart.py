"""Crash and restart (order-intake 2.design.md "Attempts", "mark_sent"; zalo-intake 6.1, 6.2): the SQLite intake queue,
the real Zalo channel, `zalo` intent and Order Assistant, a fake model and a fake ledger with the Order API's
idempotency rule.

A "process" is a queue on the file, an Order Assistant and a channel. An unclean exit is a `Crash` (a BaseException,
which nothing catches): the process is abandoned without stopping, and the next one opens the same file and recovers.
Every test checks that no second line is written and nothing is lost.
"""

from __future__ import annotations

from datetime import datetime

from zalo_order_assistant.channels.zalo import ZaloChannel
from zalo_order_assistant.events import (
    VN_TZ,
    FailureKind,
    Message,
    MessageReceived,
    Order,
    OrderPublished,
    PublishFailed,
)
from zalo_order_assistant.intake_queue import INTERRUPTED, Outcome, SqliteIntakeQueue, State
from zalo_order_assistant.order_assistant import OrderAssistant, Runner
from zalo_order_assistant.order_assistant.outcomes import not_an_order
from zalo_order_assistant.order_assistant.status import PipelineStatus
from zalo_order_assistant.order_assistant.zalo import ZaloIntent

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


class Crash(BaseException):
    """The process dies here: power cut, kill -9."""


class Model:
    """Answers a different number on each call for the same message, so asking it twice shows as a conflict."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.silent: set[str] = set()  # the process dies while the model is still working on these
        self.not_orders: set[str] = set()

    def answer(self, m: Message) -> int | None:
        """The quantity, or None when the message is not an order."""
        self.calls.append(m.key)
        if m.key in self.silent:
            raise Crash
        if m.key in self.not_orders:
            return None
        return 1 + sum(1 for c in self.calls if c == m.key)


class ScriptedIntent(ZaloIntent):
    """The real `zalo` intent, with what it reads from a message given by `Model`."""

    def __init__(self, model: Model, status: PipelineStatus) -> None:
        super().__init__(None, status)  # type: ignore[arg-type]
        self.scripted = model

    def guard(self, case):
        return None

    def ask(self, case, timeout):
        return self.scripted.answer(case.message)

    def check(self, case, answer):
        return not_an_order("receipt") if answer is None else answer

    def resolve(self, case, qty):
        m = case.message
        return Order(m.key, m.sender, qty, "2026-12-14", m.text, m.sent_at, "zalo:42")


class Process:
    def __init__(self, path, model: Model, ledger: Ledger, *, max_attempts: int = 5, lose_answers=()) -> None:
        self.q = SqliteIntakeQueue(path, max_attempts=max_attempts)
        lost = set(lose_answers)

        class Publisher:
            def publish_now(self, o: Order, traceparent: str | None = None, *, timeout: float | None = None):
                status = ledger.post(o)
                if o.key in lost:
                    raise Crash  # the line is written, but its answer never comes back
                if status in (200, 201):
                    return OrderPublished(o.key)
                return PublishFailed(o.key, FailureKind.PERMANENT, status, "idempotency_conflict")

        board = PipelineStatus(lambda: 0)
        self.assistant = OrderAssistant(self.q, [ScriptedIntent(model, board)], Publisher())
        self.runner = Runner(self.assistant, tick_seconds=0.01)
        self.channel = ZaloChannel(self.q, self.runner)
        self.recovery = self.q.recover()

    def read(self, *messages: Message) -> None:
        for m in messages:
            self.channel.notify(MessageReceived(m))
        self.resume()

    def resume(self) -> None:
        """Handle what is due, until there is nothing or the process dies."""
        try:
            while self.assistant.step():
                pass
        except Crash:
            pass

    def stop_cleanly(self) -> None:
        self.runner.stop()
        self.runner.run()
        self.q.shutdown()

    def state(self, k: str):
        return self.q.get("zalo", f"g1/{k}")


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
    import threading

    model, ledger = Model(), Ledger()
    entered, release = threading.Event(), threading.Event()
    p1 = Process(tmp_path / "intake.db", model, ledger)
    p1.assistant.intents["zalo"].ask = lambda case, timeout: (entered.set(), release.wait(5), 2)[-1]
    p1.runner.stop_timeout_seconds = 0.05
    running = threading.Thread(target=p1.runner.run)
    running.start()
    p1.channel.notify(MessageReceived(msg("a")))
    assert entered.wait(2)
    p1.runner.stop()
    running.join(2)
    release.set()
    p1.runner.worker_thread.join(2)
    assert not running.is_alive() and not p1.runner.worker_thread.is_alive() and ledger.posts == []
    p1.q.shutdown()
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
